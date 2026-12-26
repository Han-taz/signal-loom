"""Formula conditions: tokenizer, typed parser, Decimal evaluator. No eval, no future access.

    expr  := or;  or := and ("or" and)*;  and := not ("and" not)*
    not   := "not" not | cmp;  cmp := sum (("<"|"<="|">"|">=") sum)?
    sum   := term (("+"|"-") term)*;  term := unary (("*"|"/") unary)*
    unary := "-" unary | atom ("[" INT "]")?
    atom  := NUMBER | FIELD | FUNC "(" args ")" | "(" expr ")"

A shift is a non-negative literal, so a formula cannot name a future bar. Missing history and
division by zero make a value None ("not ready"), and None spreads to everything that uses it.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, fields
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext
from enum import StrEnum
from typing import Literal, assert_never

from app.workflow.warmup import settling_bars

MAX_LENGTH = 500
MAX_NODES = 64
MAX_DEPTH = 16
MAX_PERIOD = 500

FieldName = Literal["open", "high", "low", "close", "volume"]
ArithmeticOp = Literal["+", "-", "*", "/"]
CompareOp = Literal["<", "<=", ">", ">="]
WindowName = Literal["sma", "ema", "rsi", "stdev", "highest", "lowest", "change"]
PointName = Literal["abs", "min", "max"]
CrossName = Literal["crosses_above", "crosses_below"]


class FormulaErrorCode(StrEnum):
    TOO_LONG = "too_long"
    TOO_MANY_NODES = "too_many_nodes"
    TOO_DEEP = "too_deep"
    UNEXPECTED_CHARACTER = "unexpected_character"
    UNEXPECTED_TOKEN = "unexpected_token"
    UNKNOWN_NAME = "unknown_name"
    WRONG_TYPE = "wrong_type"
    WRONG_ARGUMENT_COUNT = "wrong_argument_count"
    INVALID_PERIOD = "invalid_period"
    INVALID_SHIFT = "invalid_shift"
    NO_MARKET_DATA = "no_market_data"


class FormulaError(ValueError):
    """Rejected formula. `position` is the zero-based character offset of the problem."""

    def __init__(self, code: FormulaErrorCode, position: int, message: str) -> None:
        super().__init__(f"{message} (at character {position})")
        self.code = code
        self.position = position
        self.message = message


# --- Syntax tree: number and boolean expressions are different types --------


@dataclass(frozen=True)
class Constant:
    value: Decimal


@dataclass(frozen=True)
class Column:
    name: FieldName


@dataclass(frozen=True)
class Negate:
    operand: Numeric


@dataclass(frozen=True)
class Arithmetic:
    op: ArithmeticOp
    left: Numeric
    right: Numeric


@dataclass(frozen=True)
class Window:
    name: WindowName
    source: Numeric
    period: int


@dataclass(frozen=True)
class AverageTrueRange:
    period: int


@dataclass(frozen=True)
class PointCall:
    name: PointName
    arguments: tuple[Numeric, ...]


@dataclass(frozen=True)
class NumericShift:
    source: Numeric
    bars: int


@dataclass(frozen=True)
class Compare:
    op: CompareOp
    left: Numeric
    right: Numeric


@dataclass(frozen=True)
class Cross:
    name: CrossName
    left: Numeric
    right: Numeric


@dataclass(frozen=True)
class Not:
    operand: Condition


@dataclass(frozen=True)
class Logic:
    op: Literal["and", "or"]
    left: Condition
    right: Condition


@dataclass(frozen=True)
class ConditionShift:
    source: Condition
    bars: int


Numeric = (
    Constant | Column | Negate | Arithmetic | Window | AverageTrueRange | PointCall | NumericShift
)
Condition = Compare | Cross | Not | Logic | ConditionShift
Node = Numeric | Condition
NUMERIC_TYPES = (
    Constant,
    Column,
    Negate,
    Arithmetic,
    Window,
    AverageTrueRange,
    PointCall,
    NumericShift,
)


@dataclass(frozen=True)
class Formula:
    """A parsed formula. The value is defined from `warm_up` bars on, barring zero division."""

    root: Condition
    text: str
    warm_up: int
    uses_all_history: bool
    # Bars after which the first one no longer matters. Equals `warm_up` without ema and rsi.
    settled: int
    reads_volume: bool


@dataclass(frozen=True)
class BarColumns:
    """Completed bars, oldest first."""

    open: Sequence[Decimal]
    high: Sequence[Decimal]
    low: Sequence[Decimal]
    close: Sequence[Decimal]
    volume: Sequence[Decimal]

    def __post_init__(self) -> None:
        columns = [getattr(self, column.name) for column in fields(self)]
        if len({len(column) for column in columns}) != 1:
            raise ValueError("every column needs the same number of bars")
        for column in columns:
            for value in column:
                if not isinstance(value, Decimal) or not value.is_finite():
                    raise ValueError(f"bar values must be finite Decimals, got {value!r}")

    def __len__(self) -> int:
        return len(self.close)

    def tail(self, count: int) -> BarColumns:
        start = max(0, len(self) - count)
        return BarColumns(
            self.open[start:], self.high[start:], self.low[start:], self.close[start:],
            self.volume[start:],
        )


# --- Tokenizer --------------------------------------------------------------

TOKEN = re.compile(
    r"(?P<number>[0-9]+(?:\.[0-9]+)?)|(?P<name>[A-Za-z_][A-Za-z0-9_]*)|(?P<symbol><=|>=|[-+*/<>(),\[\]])"
)
KEYWORDS = frozenset({"and", "or", "not"})
COLUMNS: dict[str, FieldName] = {
    "open": "open", "high": "high", "low": "low", "close": "close", "volume": "volume",
}
WINDOWS: dict[str, WindowName] = {
    "sma": "sma", "ema": "ema", "rsi": "rsi", "stdev": "stdev", "highest": "highest",
    "lowest": "lowest", "change": "change",
}
POINT_CALLS: dict[str, tuple[PointName, int]] = {
    "abs": ("abs", 1), "min": ("min", 2), "max": ("max", 2),
}
CROSSES: dict[str, CrossName] = {
    "crosses_above": "crosses_above", "crosses_below": "crosses_below",
}
COMPARISONS: dict[str, CompareOp] = {"<": "<", "<=": "<=", ">": ">", ">=": ">="}
SUMS: dict[str, ArithmeticOp] = {"+": "+", "-": "-"}
PRODUCTS: dict[str, ArithmeticOp] = {"*": "*", "/": "/"}
FUNCTIONS = frozenset({"atr", *WINDOWS, *POINT_CALLS, *CROSSES})


@dataclass(frozen=True)
class Token:
    kind: Literal["number", "name", "symbol", "end"]
    text: str
    position: int


def _tokenize(text: str) -> list[Token]:
    tokens: list[Token] = []
    position = 0
    while position < len(text):
        if text[position] in " \t\r\n":
            position += 1
            continue
        match = TOKEN.match(text, position)
        if match is None:
            raise FormulaError(
                FormulaErrorCode.UNEXPECTED_CHARACTER,
                position,
                f"unexpected character {text[position]!r}",
            )
        kind: Literal["number", "name", "symbol"] = (
            "number" if match["number"] else "name" if match["name"] else "symbol"
        )
        tokens.append(Token(kind, match.group(), position))
        position = match.end()
    return [*tokens, Token("end", "", len(text))]


# --- Parser -----------------------------------------------------------------


class _Parser:
    def __init__(self, text: str) -> None:
        self._tokens = _tokenize(text)
        self._next = 0
        self._nodes = 0
        self._depth = 1
        self.uses_market_data = False

    def parse(self) -> Condition:
        start = self._peek()
        node = self._or()
        if self._peek().kind != "end":
            raise self._unexpected("an operator or the end of the formula")
        root = self._condition(node, start)
        if not self.uses_market_data:
            raise FormulaError(
                FormulaErrorCode.NO_MARKET_DATA,
                start.position,
                "the formula must use a price, volume or atr",
            )
        return root

    # Grammar levels, loosest first.

    def _or(self) -> Node:
        return self._logic("or", self._and)

    def _and(self) -> Node:
        return self._logic("and", self._not)

    def _logic(self, op: Literal["and", "or"], operand: Callable[[], Node]) -> Node:
        start = self._peek()
        left = operand()
        while (operator := self._accept(op)) is not None:
            before = self._condition(left, start)
            right_start = self._peek()
            right = self._condition(operand(), right_start)
            left = self._count(Logic(op, before, right), operator)
        return left

    def _not(self) -> Node:
        operator = self._accept("not")
        if operator is None:
            return self._compare()
        start = self._peek()
        operand = self._condition(self._nested(operator, self._not), start)
        return self._count(Not(operand), operator)

    def _compare(self) -> Node:
        start = self._peek()
        left = self._sum()
        op = COMPARISONS.get(self._peek().text)
        if op is None:
            return left
        operator = self._take()
        before = self._number(left, start)
        right_start = self._peek()
        right = self._number(self._sum(), right_start)
        if self._peek().text in COMPARISONS:
            raise self._unexpected("'and' between two comparisons")
        return self._count(Compare(op, before, right), operator)

    def _sum(self) -> Node:
        return self._arithmetic(SUMS, self._term)

    def _term(self) -> Node:
        return self._arithmetic(PRODUCTS, self._unary)

    def _arithmetic(self, ops: dict[str, ArithmeticOp], operand: Callable[[], Node]) -> Node:
        start = self._peek()
        left = operand()
        while (op := ops.get(self._peek().text)) is not None:
            operator = self._take()
            before = self._number(left, start)
            right_start = self._peek()
            right = self._number(operand(), right_start)
            left = self._count(Arithmetic(op, before, right), operator)
        return left

    def _unary(self) -> Node:
        operator = self._accept("-")
        if operator is not None:
            start = self._peek()
            operand = self._number(self._nested(operator, self._unary), start)
            return self._count(Negate(operand), operator)
        atom = self._atom()
        bracket = self._accept("[")
        if bracket is None:
            return atom
        bars = self._integer(FormulaErrorCode.INVALID_SHIFT, "a shift", 0)
        self._expect("]")
        if isinstance(atom, NUMERIC_TYPES):
            return self._count(NumericShift(atom, bars), bracket)
        return self._count(ConditionShift(atom, bars), bracket)

    def _atom(self) -> Node:
        token = self._peek()
        if token.text != "(" and (token.kind in {"symbol", "end"} or token.text in KEYWORDS):
            raise self._unexpected("a value")
        self._take()
        if token.kind == "number":
            return self._count(Constant(Decimal(token.text)), token)
        if token.text == "(":
            inside = self._nested(token, self._or)
            self._expect(")")
            return inside
        if token.text in COLUMNS:
            self.uses_market_data = True
            return self._count(Column(COLUMNS[token.text]), token)
        if token.text not in FUNCTIONS:
            raise FormulaError(
                FormulaErrorCode.UNKNOWN_NAME, token.position, f"unknown name {token.text!r}"
            )
        self._expect("(")
        return self._nested(token, lambda: self._call(token))

    def _call(self, name: Token) -> Node:
        node: Node
        if name.text == "atr":
            self.uses_market_data = True
            node = AverageTrueRange(self._period())
        elif name.text in WINDOWS:
            source = self._argument()
            self._separator(name, 2)
            node = Window(WINDOWS[name.text], source, self._period())
        elif name.text in POINT_CALLS:
            point, count = POINT_CALLS[name.text]
            node = PointCall(point, self._arguments(name, count))
        else:
            left, right = self._arguments(name, 2)
            node = Cross(CROSSES[name.text], left, right)
        if self._peek().text == ",":
            raise self._wrong_count(name)
        self._expect(")")
        return self._count(node, name)

    def _arguments(self, name: Token, count: int) -> tuple[Numeric, ...]:
        found = [self._argument()]
        while len(found) < count:
            self._separator(name, count)
            found.append(self._argument())
        return tuple(found)

    def _argument(self) -> Numeric:
        start = self._peek()
        return self._number(self._or(), start)

    def _separator(self, name: Token, count: int) -> None:
        if self._peek().text == ")":
            raise self._wrong_count(name)
        self._expect(",")

    def _wrong_count(self, name: Token) -> FormulaError:
        wanted = 1 if name.text in {"atr", "abs"} else 2
        return FormulaError(
            FormulaErrorCode.WRONG_ARGUMENT_COUNT,
            self._peek().position,
            f"{name.text} takes {wanted} argument{'s' if wanted > 1 else ''}",
        )

    def _period(self) -> int:
        return self._integer(FormulaErrorCode.INVALID_PERIOD, "a period", 1)

    def _integer(self, code: FormulaErrorCode, what: str, lowest: int) -> int:
        token = self._take()
        message = f"{what} must be a whole number from {lowest} to {MAX_PERIOD}"
        if token.kind != "number" or "." in token.text:
            raise FormulaError(code, token.position, message)
        value = int(token.text)
        if not lowest <= value <= MAX_PERIOD:
            raise FormulaError(code, token.position, message)
        return value

    # Types and limits.

    def _number(self, node: Node, start: Token) -> Numeric:
        if isinstance(node, NUMERIC_TYPES):
            return node
        raise FormulaError(
            FormulaErrorCode.WRONG_TYPE, start.position, "a number is needed here, not a condition"
        )

    def _condition(self, node: Node, start: Token) -> Condition:
        if isinstance(node, NUMERIC_TYPES):
            raise FormulaError(
                FormulaErrorCode.WRONG_TYPE,
                start.position,
                "a condition such as close > open is needed here, not a number",
            )
        return node

    def _count[NodeT: Node](self, node: NodeT, token: Token) -> NodeT:
        self._nodes += 1
        if self._nodes > MAX_NODES:
            raise FormulaError(
                FormulaErrorCode.TOO_MANY_NODES,
                token.position,
                f"a formula may have at most {MAX_NODES} parts",
            )
        return node

    def _nested(self, token: Token, parse: Callable[[], Node]) -> Node:
        """Parentheses, calls, `not` and unary minus each add one level."""
        self._depth += 1
        if self._depth > MAX_DEPTH:
            raise FormulaError(
                FormulaErrorCode.TOO_DEEP,
                token.position,
                f"a formula may be nested at most {MAX_DEPTH} levels deep",
            )
        node = parse()
        self._depth -= 1
        return node

    # Token stream.

    def _peek(self) -> Token:
        return self._tokens[self._next]

    def _take(self) -> Token:
        token = self._tokens[self._next]
        if token.kind != "end":
            self._next += 1
        return token

    def _accept(self, text: str) -> Token | None:
        return self._take() if self._peek().text == text else None

    def _expect(self, text: str) -> None:
        if self._accept(text) is None:
            raise self._unexpected(repr(text))

    def _unexpected(self, wanted: str) -> FormulaError:
        token = self._peek()
        found = "the formula ends" if token.kind == "end" else f"found {token.text!r}"
        return FormulaError(
            FormulaErrorCode.UNEXPECTED_TOKEN, token.position, f"expected {wanted}, {found}"
        )


def parse_formula(text: str) -> Formula:
    """Parse and type-check. Raises FormulaError with a position; never anything else."""
    if len(text) > MAX_LENGTH:
        raise FormulaError(
            FormulaErrorCode.TOO_LONG, MAX_LENGTH, f"a formula may have at most {MAX_LENGTH} characters"
        )
    root = _Parser(text).parse()
    return Formula(
        root, write_formula(root), _warm_up(root), _uses_all_history(root), _settled(root), _reads_volume(root)
    )


# --- Static analysis --------------------------------------------------------


def _children(node: Node) -> tuple[Node, ...]:
    match node:
        case Constant() | Column() | AverageTrueRange():
            return ()
        case Negate(operand) | Not(operand):
            return (operand,)
        case Window(_, source, _) | NumericShift(source, _) | ConditionShift(source, _):
            return (source,)
        case PointCall(_, arguments):
            return arguments
        case Arithmetic(_, left, right) | Compare(_, left, right) | Cross(_, left, right):
            return (left, right)
        case Logic(_, left, right):
            return (left, right)
        case _:
            assert_never(node)


def _warm_up(node: Node) -> int:
    """Bars needed before the first value."""
    below = max(map(_warm_up, _children(node)), default=1)
    match node:
        case Window(name, _, period):
            return below + (period if name in {"rsi", "change"} else period - 1)
        case AverageTrueRange(period):
            return period + 1
        case NumericShift(_, bars) | ConditionShift(_, bars):
            return below + bars
        case Cross():
            return below + 1
        case _:
            return below


def _settled(node: Node) -> int:
    """Bars needed until ema and rsi carry no trace of the first one, as the indicator node reads."""
    if isinstance(node, Window) and (steps := settling_bars(node.name, node.period)):
        return _settled(node.source) + steps - 1
    below = max(map(_settled, _children(node)), default=1)
    return below + _warm_up(node) - max(map(_warm_up, _children(node)), default=1)


def _reads_volume(node: Node) -> bool:
    return node == Column("volume") or any(map(_reads_volume, _children(node)))


def _uses_all_history(node: Node) -> bool:
    """ema and rsi carry every earlier bar forward; everything else sees a fixed window."""
    if isinstance(node, Window) and node.name in {"ema", "rsi"}:
        return True
    return any(map(_uses_all_history, _children(node)))


LEVELS = {"or": 1, "and": 2, "<": 4, "<=": 4, ">": 4, ">=": 4, "+": 5, "-": 5, "*": 6, "/": 6}
NOT_LEVEL, UNARY_LEVEL, ATOM_LEVEL = 3, 7, 8


def write_formula(node: Node, needed: int = 0) -> str:
    """Canonical text with the fewest parentheses. Parsing it gives the same tree."""
    match node:
        case Constant(value):
            level, text = ATOM_LEVEL, format(value, "f")
        case Column(name):
            level, text = ATOM_LEVEL, name
        case Negate(operand):
            level, text = UNARY_LEVEL, f"-{write_formula(operand, UNARY_LEVEL)}"
        case Not(operand):
            level, text = NOT_LEVEL, f"not {write_formula(operand, NOT_LEVEL)}"
        case Window(name, source, period):
            level, text = ATOM_LEVEL, f"{name}({write_formula(source)}, {period})"
        case AverageTrueRange(period):
            level, text = ATOM_LEVEL, f"atr({period})"
        case PointCall(name, arguments):
            level, text = ATOM_LEVEL, f"{name}({', '.join(map(write_formula, arguments))})"
        case Cross(name, left, right):
            level, text = ATOM_LEVEL, f"{name}({write_formula(left)}, {write_formula(right)})"
        case NumericShift(source, bars) | ConditionShift(source, bars):
            level, text = UNARY_LEVEL, f"{write_formula(source, ATOM_LEVEL)}[{bars}]"
        case Arithmetic(op, left, right) | Compare(op, left, right) | Logic(op, left, right):
            level = LEVELS[op]
            # Comparisons do not chain, so both of their sides bind tighter.
            left_level = level + 1 if isinstance(node, Compare) else level
            text = f"{write_formula(left, left_level)} {op} {write_formula(right, level + 1)}"
        case _:
            assert_never(node)
    return f"({text})" if level < needed else text


# --- Evaluator --------------------------------------------------------------

NumberSeries = list[Decimal | None]
FlagSeries = list[bool | None]
ZERO, ONE, HUNDRED = Decimal("0"), Decimal("1"), Decimal("100")
EIGHT_PLACES = Decimal("0.00000001")
# Fixed so a caller's decimal context cannot change a signal.
ARITHMETIC = Context(prec=28)


def evaluate(formula: Formula, bars: BarColumns) -> bool | None:
    """The condition at the last bar, or None when it is not ready."""
    if len(bars) < formula.warm_up:
        return None
    seen = bars if formula.uses_all_history else bars.tail(formula.warm_up)
    return evaluate_series(formula, seen)[-1]


def evaluate_series(formula: Formula, bars: BarColumns) -> FlagSeries:
    """The condition at every bar. Entry `i` uses only bars up to `i`."""
    with localcontext(ARITHMETIC):
        return _flags(formula.root, bars)


def _numbers(node: Numeric, bars: BarColumns) -> NumberSeries:
    match node:
        case Constant(value):
            return [value] * len(bars)
        case Column(name):
            return _column(bars, name)
        case Negate(operand):
            return _lift(lambda v: -v[0], [_numbers(operand, bars)])
        case Arithmetic(op, left, right):
            return _lift(ARITHMETIC_OPS[op], [_numbers(left, bars), _numbers(right, bars)])
        case PointCall(name, arguments):
            return _lift(POINT_OPS[name], [_numbers(a, bars) for a in arguments])
        case Window(name, source, period):
            return WINDOW_OPS[name](_numbers(source, bars), period)
        case AverageTrueRange(period):
            return _rolling(_true_ranges(bars), period, _mean)
        case NumericShift(source, count):
            return _shift(_numbers(source, bars), count)
        case _:
            assert_never(node)


def _flags(node: Condition, bars: BarColumns) -> FlagSeries:
    match node:
        case Compare(op, left, right):
            return _lift(COMPARE_OPS[op], [_numbers(left, bars), _numbers(right, bars)])
        case Cross(name, left, right):
            a, b = _numbers(left, bars), _numbers(right, bars)
            if name == "crosses_below":
                a, b = b, a
            return _lift(
                lambda v: v[0] > v[1] and v[2] <= v[3], [a, b, _shift(a, 1), _shift(b, 1)]
            )
        case Not(operand):
            return _lift(lambda v: not v[0], [_flags(operand, bars)])
        case Logic(op, left, right):
            both = [_flags(left, bars), _flags(right, bars)]
            return _lift(all if op == "and" else any, both)
        case ConditionShift(source, count):
            return _shift(_flags(source, bars), count)
        case _:
            assert_never(node)


def _column(bars: BarColumns, name: FieldName) -> NumberSeries:
    match name:
        case "open":
            return list(bars.open)
        case "high":
            return list(bars.high)
        case "low":
            return list(bars.low)
        case "close":
            return list(bars.close)
        case "volume":
            return list(bars.volume)
        case _:
            assert_never(name)


def _lift[InT, OutT](
    combine: Callable[[Sequence[InT]], OutT | None], series: Sequence[Sequence[InT | None]]
) -> list[OutT | None]:
    """Apply `combine` bar by bar; one missing input makes the bar missing."""
    out: list[OutT | None] = []
    for row in zip(*series, strict=True):
        ready = [value for value in row if value is not None]
        out.append(combine(ready) if len(ready) == len(row) else None)
    return out


def _shift[T](series: list[T | None], count: int) -> list[T | None]:
    lead: list[T | None] = [None] * min(count, len(series))
    return lead + series[: len(series) - len(lead)]


def _rolling(
    series: NumberSeries, length: int, reduce: Callable[[Sequence[Decimal]], Decimal]
) -> NumberSeries:
    out: NumberSeries = []
    for end in range(1, len(series) + 1):
        window = [v for v in series[max(0, end - length) : end] if v is not None]
        out.append(reduce(window) if len(window) == length else None)
    return out


def _mean(window: Sequence[Decimal]) -> Decimal:
    return sum(window, ZERO) / len(window)


def _population_stdev(window: Sequence[Decimal]) -> Decimal:
    mean = _mean(window)
    return _mean([(v - mean) * (v - mean) for v in window]).sqrt()


def _smoothed(series: NumberSeries, period: int, alpha: Decimal) -> NumberSeries:
    """Exponential average seeded with the first full mean. A missing bar restarts the seed."""
    out: NumberSeries = []
    seed: list[Decimal] = []
    average: Decimal | None = None
    for value in series:
        if value is None:
            seed, average = [], None
        elif average is not None:
            average += alpha * (value - average)
        else:
            seed.append(value)
            if len(seed) == period:
                average = _mean(seed)
        out.append(average)
    return out


def _rounded(series: NumberSeries) -> NumberSeries:
    """Eight decimals, as the indicator node rounds, so that both agree at a threshold."""
    return [v.quantize(EIGHT_PLACES, rounding=ROUND_HALF_UP) if v is not None else None for v in series]


def _ema(series: NumberSeries, period: int) -> NumberSeries:
    return _rounded(_smoothed(series, period, Decimal(2) / Decimal(period + 1)))


def _rsi(series: NumberSeries, period: int) -> NumberSeries:
    moves = _change(series, 1)
    alpha = ONE / Decimal(period)
    gains = _smoothed(_lift(lambda v: max(v[0], ZERO), [moves]), period, alpha)
    losses = _smoothed(_lift(lambda v: max(-v[0], ZERO), [moves]), period, alpha)

    def strength(pair: Sequence[Decimal]) -> Decimal:
        gain, loss = pair
        total = gain + loss
        return Decimal("50") if total == 0 else HUNDRED * gain / total

    return _rounded(_lift(strength, [gains, losses]))


def _change(series: NumberSeries, period: int) -> NumberSeries:
    return _lift(lambda v: v[0] - v[1], [series, _shift(series, period)])


def _true_ranges(bars: BarColumns) -> NumberSeries:
    highs = _column(bars, "high")
    lows = _column(bars, "low")
    before = _shift(_column(bars, "close"), 1)
    return _lift(
        lambda v: max(v[0] - v[1], abs(v[0] - v[2]), abs(v[1] - v[2])), [highs, lows, before]
    )


def _divide(pair: Sequence[Decimal]) -> Decimal | None:
    return None if pair[1] == 0 else pair[0] / pair[1]


ARITHMETIC_OPS: dict[ArithmeticOp, Callable[[Sequence[Decimal]], Decimal | None]] = {
    "+": lambda v: v[0] + v[1],
    "-": lambda v: v[0] - v[1],
    "*": lambda v: v[0] * v[1],
    "/": _divide,
}
POINT_OPS: dict[PointName, Callable[[Sequence[Decimal]], Decimal]] = {
    "abs": lambda v: abs(v[0]),
    "min": min,
    "max": max,
}
COMPARE_OPS: dict[CompareOp, Callable[[Sequence[Decimal]], bool]] = {
    "<": lambda v: v[0] < v[1],
    "<=": lambda v: v[0] <= v[1],
    ">": lambda v: v[0] > v[1],
    ">=": lambda v: v[0] >= v[1],
}
WINDOW_OPS: dict[WindowName, Callable[[NumberSeries, int], NumberSeries]] = {
    "sma": lambda series, period: _rounded(_rolling(series, period, _mean)),
    "ema": _ema,
    "rsi": _rsi,
    "stdev": lambda series, period: _rolling(series, period, _population_stdev),
    "highest": lambda series, period: _rolling(series, period, max),
    "lowest": lambda series, period: _rolling(series, period, min),
    "change": _change,
}
