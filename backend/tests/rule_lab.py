"""What a rule does on random prices, computed without any code of the sentence reader.

Two inputs lead to the same `Behaviour`: a rule that a test writes down as code (`Rule`), and a
workflow graph, which is walked block by block. Comparing them day by day finds a rule that sells on
the wrong side, whatever the reader believes about it. Nothing here may import `sentence`,
`graph_reading`, `rule_edits` or `strategy_spec`. `test_rule_corpus.py` proves the walk against the
engine that trades.
"""

from __future__ import annotations

import ast
import itertools
import math
import random
import statistics
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from decimal import Decimal
from functools import cache, cached_property
from typing import Literal

from app.workflow.models import WorkflowGraph

WARM_UP = 420
DAYS = 760

Series = tuple[float, ...]
Flags = tuple[bool, ...]
_NAN = float("nan")


@dataclass(frozen=True, eq=False)
class Prices:
    """Daily prices with trends, crashes, gaps and days of heavy trading, so that every rule fires."""

    open: Series
    high: Series
    low: Series
    close: Series
    volume: Series

    @cached_property
    def memo(self) -> dict[object, Series]:
        return {}


@cache
def random_prices(seed: int, symbol: str) -> Prices:
    rng = random.Random(f"{seed}:{symbol}")
    price = 70_000.0 if symbol.startswith("KRX") else 150.0
    center, trend = math.log(price), 0.0
    rows: list[tuple[float, float, float, float, float]] = []
    before = price
    for _ in range(DAYS):
        if rng.random() < 0.04:
            trend = rng.choice((-0.018, -0.006, 0.0, 0.006, 0.018))
        pull = 0.01 * (center - math.log(before))
        opened = before * math.exp(rng.gauss(0, 0.012) + (rng.choice((-0.04, 0.04)) if rng.random() < 0.05 else 0))
        closed = before * math.exp(trend + pull + rng.gauss(0, 0.02))
        high = max(opened, closed) * (1 + abs(rng.gauss(0, 0.006)))
        low = min(opened, closed) * (1 - abs(rng.gauss(0, 0.006)))
        volume = 1_000_000 * math.exp(rng.gauss(0, 0.5)) * (4 if rng.random() < 0.05 else 1)
        digits = 0 if price > 1000 else 2
        rows.append((round(opened, digits), round(high, digits), round(low, digits), round(closed, digits), round(volume)))
        before = rows[-1][3]
    return Prices(*(tuple(column) for column in zip(*rows, strict=True)))


# -- indicators ----------------------------------------------------------------------------------


def _windows(values: Series, period: int, of: Callable[[Series], float]) -> Series:
    return tuple(of(values[i - period + 1 : i + 1]) if i >= period - 1 else _NAN for i in range(len(values)))


def _shift(values: Series, days: int) -> Series:
    return (_NAN,) * days + values[: len(values) - days] if days else values


def _ema(values: Series, period: int) -> Series:
    start = next(i for i, v in enumerate(values) if not math.isnan(v)) + period - 1
    now = sum(values[start - period + 1 : start + 1]) / period
    out = [_NAN] * start + [now]
    for value in values[start + 1 :]:
        now += (value - now) * 2 / (period + 1)
        out.append(now)
    return tuple(out)


def _rsi(values: Series, period: int) -> Series:
    moves = [b - a for a, b in itertools.pairwise(values)]
    up = sum(max(m, 0) for m in moves[:period]) / period
    down = sum(max(-m, 0) for m in moves[:period]) / period
    out = [_NAN] * period
    for i in range(period, len(values)):
        if i > period:
            up = (up * (period - 1) + max(moves[i - 1], 0)) / period
            down = (down * (period - 1) + max(-moves[i - 1], 0)) / period
        out.append(100 - 100 / (1 + up / down) if down else 100.0)
    return tuple(out)


def _pairs(a: Series, b: Series, of: Callable[[float, float], float]) -> Series:
    return tuple(of(x, y) for x, y in zip(a, b, strict=True))


def _sma(values: Series, period: int) -> Series:
    return _windows(values, period, lambda w: sum(w) / period)


def _compute(p: Prices, name: str, period: int) -> Series:
    match name:
        case "close":
            return p.close
        case "sma":
            return _sma(p.close, period)
        case "ema":
            return _ema(p.close, period)
        case "rsi":
            return _rsi(p.close, period)
        case "momentum_pct":
            return _pairs(p.close, _shift(p.close, period), lambda c, b: c / b - 1)
        case "bollinger_upper" | "bollinger_lower":
            side = 2 if name.endswith("upper") else -2
            return _windows(p.close, period, lambda w: statistics.fmean(w) + side * statistics.pstdev(w))
        case "macd_hist":
            slow, signal = round(period * 26 / 12), round(period * 9 / 12)
            line = _pairs(_ema(p.close, period), _ema(p.close, slow), lambda a, b: a - b)
            return _pairs(line, _ema(line, signal), lambda a, b: a - b)
        case "donchian_high":
            return _shift(_windows(p.high, period, max), 1)
        case "donchian_low":
            return _shift(_windows(p.low, period, min), 1)
        case "drawdown_pct":
            return _pairs(p.close, _windows(p.high, period, max), lambda c, h: c / h - 1)
        case "disparity_pct":
            return _pairs(p.close, _sma(p.close, period), lambda c, a: c / a - 1)
    raise AssertionError(f"no indicator {name}")


def indicator(p: Prices, name: str, period: int) -> Series:
    key = (name, period)
    if key not in p.memo:
        p.memo[key] = _compute(p, name, period)
    return p.memo[key]


_TESTS: dict[str, Callable[[float, float, float, float], bool]] = {
    "gt": lambda a, b, _a, _b: a > b,
    "gte": lambda a, b, _a, _b: a >= b,
    "lt": lambda a, b, _a, _b: a < b,
    "lte": lambda a, b, _a, _b: a <= b,
    "crosses_above": lambda a, b, before, was: before <= was and a > b,
    "crosses_below": lambda a, b, before, was: before >= was and a < b,
}


def compare(a: Series, operator: str, b: Series) -> Flags:
    test = _TESTS[operator]
    return tuple(test(x, y, *before) for x, y, before in zip(a, b, zip(_shift(a, 1), _shift(b, 1), strict=True), strict=True))


def _all(flags: list[Flags]) -> Flags:
    return tuple(map(all, zip(*flags, strict=True)))


def _any(flags: list[Flags]) -> Flags:
    return tuple(map(any, zip(*flags, strict=True))) if flags else (False,) * DAYS


def _not(flags: Flags) -> Flags:
    return tuple(not f for f in flags)


# -- a rule as a test writes it down -------------------------------------------------------------


@dataclass(frozen=True)
class When:
    """One condition: a price or an indicator, a comparison, and a number or a second line."""

    left: str
    operator: str
    right: float | str
    # The stock it looks at, when that is not the traded one.
    of: str = ""

    def on(self, seed: int, traded: str) -> Flags:
        p = random_prices(seed, self.of or traded)
        a = self.series(p, self.left)
        b = self.series(p, self.right) if isinstance(self.right, str) else (float(self.right),) * DAYS
        return compare(a, self.operator, b)

    @staticmethod
    def series(p: Prices, name: str) -> Series:
        """"close", "rsi14", "sma200", "volume/20", "value", "change", "gap", "down4", "up3"."""
        head = name.rstrip("0123456789")
        period = int(name[len(head) :] or 0)
        match head:
            case "volume/":
                return _pairs(p.volume, _shift(_sma(p.volume, period), 1), lambda v, a: v / a)
            case "value/":
                money = _pairs(p.close, p.volume, lambda c, v: c * v)
                return _pairs(money, _shift(_sma(money, period), 1), lambda v, a: v / a)
            case "change":
                return _pairs(p.close, _shift(p.close, 1), lambda c, b: c / b - 1)
            case "gap":
                return _pairs(p.open, _shift(p.close, 1), lambda o, b: o / b - 1)
            case "down" | "up":
                sign = -1 if head == "down" else 1
                moved = _pairs(p.close, _shift(p.close, 1), lambda c, b: float(sign * (c - b) > 0))
                return _windows(moved, period, min)
        return indicator(p, head, period)

    def flipped(self) -> When:
        opposite = {"gt": "lte", "gte": "lt", "lt": "gte", "lte": "gt"}[self.operator]
        return replace(self, operator=opposite)


Any = Literal["all", "any"]


@dataclass(frozen=True)
class Rule:
    """A strategy as code. Selling comes before buying."""

    symbol: str
    buys: tuple[When, ...]
    how: Any = "all"
    # Conditions that always have to hold, such as the state of the market.
    only: tuple[When, ...] = ()
    sells: tuple[When, ...] = ()
    stop: str | None = None
    profit: str | None = None
    trail: str | None = None
    wait: int = 3
    size: str = "0.2"
    # Several purchases: the share of each, and the most that is held.
    steps: tuple[str, str] | None = None
    shares: str | None = None
    order: str = "market"
    policy: str = "APPROVAL_REQUIRED"

    def behaviour(self, seeds: tuple[int, ...]) -> Behaviour:
        enter: list[bool] = []
        leave: list[bool] = []
        for seed in seeds:
            buys = [w.on(seed, self.symbol) for w in self.buys]
            allowed = [w.on(seed, self.symbol) for w in self.only]
            sells = _any([w.on(seed, self.symbol) for w in self.sells])
            good = _all([_all(buys) if self.how == "all" else _any(buys), *allowed])
            enter += [g and not s for g, s in zip(good, sells, strict=True)][WARM_UP:]
            leave += sells[WARM_UP:]
        stops = {k: v for k, v in (("stop", self.stop), ("profit", self.profit), ("trail", self.trail)) if v}
        size = {"steps": "/".join(self.steps)} if self.steps else {"shares": self.shares} if self.shares else {"size": self.size}
        wait = {"wait": str(self.wait)} if stops else {}
        settings = {**stops, **wait, **size, "order": self.order, "policy": self.policy}
        return Behaviour(self.symbol, tuple(enter), tuple(leave), {k: _plain(v) for k, v in settings.items()})


def _plain(value: str) -> str:
    try:
        return "/".join(f"{Decimal(v).normalize():f}" for v in value.split("/"))
    except ArithmeticError:
        return value


@dataclass(frozen=True)
class Behaviour:
    """On which days a rule buys and sells, and the numbers that say how much and when to stop."""

    symbol: str
    enter: Flags
    leave: Flags
    settings: dict[str, str] = field(default_factory=dict)

    def differs_from(self, other: Behaviour) -> str:
        """What a person would notice first, or "" when both do the same on every day."""
        if self.symbol != other.symbol:
            return f"trades {other.symbol} and not {self.symbol}"
        for name, mine, theirs in (("buys", self.enter, other.enter), ("sells", self.leave, other.leave)):
            wrong = sum(a != b for a, b in zip(mine, theirs, strict=True))
            if wrong:
                return f"{name} differently on {wrong} of {len(mine)} days"
        if self.settings != other.settings:
            return f"has {other.settings} and not {self.settings}"
        return ""


# -- a graph, block by block ---------------------------------------------------------------------


class NotOneRule(ValueError):
    """The graph trades several stocks or has a block without a direction of its own."""


@dataclass(frozen=True)
class _Said:
    buys: Flags
    sells: Flags
    stops: dict[str, str]


def _formula(p: Prices, text: str) -> Flags:
    """`volume >= 2 * sma(volume, 20)[1]`, evaluated by Python's own parser."""
    columns = {name: getattr(p, name) for name in ("open", "high", "low", "close", "volume")}
    signs = {ast.Gt: "gt", ast.GtE: "gte", ast.Lt: "lt", ast.LtE: "lte"}
    sums: dict[type[ast.operator], Callable[[float, float], float]] = {
        ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
        ast.Div: lambda a, b: a / b if b else _NAN,
    }  # fmt: skip
    windows: dict[str, Callable[[Series, int], Series]] = {
        "sma": _sma, "ema": _ema, "rsi": _rsi,
        "highest": lambda v, n: _windows(v, n, max), "lowest": lambda v, n: _windows(v, n, min),
    }  # fmt: skip

    def number(node: ast.expr) -> Series:
        match node:
            case ast.Name(name):
                return columns[name]
            case ast.Constant(value):
                return (float(str(value)),) * DAYS
            case ast.UnaryOp(ast.USub(), of):
                return tuple(-v for v in number(of))
            case ast.BinOp(left, op, right):
                return _pairs(number(left), number(right), sums[type(op)])
            case ast.Subscript(of, ast.Constant(days)):
                return _shift(number(of), int(str(days)))
            case ast.Call(ast.Name(name), [of, ast.Constant(period)]) if name in windows:
                return windows[name](number(of), int(str(period)))
        raise NotOneRule(f"formula {ast.unparse(node)}")

    def truth(node: ast.expr) -> Flags:
        match node:
            case ast.BoolOp(ast.And(), parts):
                return _all([truth(v) for v in parts])
            case ast.BoolOp(ast.Or(), parts):
                return _any([truth(v) for v in parts])
            case ast.UnaryOp(ast.Not(), of):
                return _not(truth(of))
            case ast.Compare(left, [op], [right]):
                return compare(number(left), signs[type(op)], number(right))
            case ast.Call(ast.Name("crosses_above" | "crosses_below" as name), [left, right]):
                return compare(number(left), name, number(right))
        raise NotOneRule(f"formula {ast.unparse(node)}")

    return truth(ast.parse(text, mode="eval").body)


def graph_behaviour(graph: WorkflowGraph, seeds: tuple[int, ...]) -> Behaviour:
    """Walk the graph from its one order back to the prices."""
    nodes = graph.node_map()

    def config(node_id: str) -> dict[str, object]:
        return {k: v for k, v in nodes[node_id].config.items() if v is not None}

    def text(node_id: str, key: str, default: str = "") -> str:
        return str(config(node_id).get(key, default))

    def upstream(node_id: str, key: str) -> str:
        return text(node_id, key) or graph.upstream_ids(node_id)[0]

    def data_of(node_id: str) -> str:
        while nodes[node_id].type == "indicator":
            node_id = upstream(node_id, "source_node_id")
        if nodes[node_id].type != "ohlcv_data":
            raise NotOneRule(f"{nodes[node_id].type} is no price")
        return node_id

    def symbol_of(node_id: str) -> str:
        symbol = nodes[data_of(node_id)].config["symbol"]
        return f"{symbol['exchange']}:{symbol['ticker']}"

    def enough(node_id: str) -> bool:
        """An indicator that is never full never lets its condition hold."""
        need = int(text(node_id, "period", "14")) if nodes[node_id].type == "indicator" else 1
        return int(text(data_of(node_id), "lookback", "60")) >= need

    def output(seed: int, node_id: str, name: str) -> Series:
        p = random_prices(seed, symbol_of(node_id))
        if name == "latest_close" or nodes[node_id].type == "ohlcv_data":
            return p.close
        return indicator(p, text(node_id, "indicator"), int(text(node_id, "period", "14")))

    def directed(flags: Flags, node_id: str) -> _Said:
        otherwise = _not(flags)
        emits, before = text(node_id, "emit_direction", "bullish"), text(node_id, "else_direction", "neutral")
        said = {d: _any([f for f, name in ((flags, emits), (otherwise, before)) if name == d]) for d in ("bullish", "bearish")}
        return _Said(said["bullish"], said["bearish"], {})

    def traded(node_id: str) -> str:
        match nodes[node_id].type:
            case "condition_filter":
                return symbol_of(upstream(node_id, "left_node_id"))
            case "logic_gate":
                return traded(text(node_id, "primary_node_id"))
            case "ohlcv_data" | "indicator":
                return symbol_of(node_id)
        return traded(upstream(node_id, "source_node_id"))

    def signal(seed: int, node_id: str) -> _Said:
        match nodes[node_id].type:
            case "condition_filter":
                left = upstream(node_id, "left_node_id")
                a = output(seed, left, text(node_id, "left_field", "value"))
                right = text(node_id, "right_node_id")
                b = output(seed, right, text(node_id, "right_field", "value")) if right else (float(text(node_id, "threshold")),) * DAYS
                if not enough(left) or (right and not enough(right)):
                    return _Said((False,) * DAYS, (False,) * DAYS, {})
                return directed(compare(a, text(node_id, "operator"), b), node_id)
            case "formula_condition":
                p = random_prices(seed, symbol_of(upstream(node_id, "source_node_id")))
                return directed(_formula(p, text(node_id, "expression")), node_id)
            case "logic_gate":
                names = [str(s) for s in nodes[node_id].config["source_node_ids"]]
                sources = {name: signal(seed, name) for name in names}
                primary = sources[text(node_id, "primary_node_id")]
                policy = text(node_id, "bearish_policy", "any")
                selling = {"any": list(sources.values()), "primary_only": [primary], "all": [], "none": []}[policy]
                sells = _all([s.sells for s in sources.values()]) if policy == "all" else _any([s.sells for s in selling])
                join = _all if text(node_id, "operator") == "and" else _any
                stops = {k: v for s in selling for k, v in s.stops.items()}
                return _Said(join([s.buys for s in sources.values()]), sells, stops)
            case "position_guard":
                before = signal(seed, upstream(node_id, "source_node_id"))
                own = {name: text(node_id, key) for name, key in _STOPS.items() if text(node_id, key)}
                return replace(before, stops={**before.stops, **own, "wait": text(node_id, "reentry_cooldown_bars", "3")})
            case "ai_signal":
                return signal(seed, upstream(node_id, "source_node_id"))
        raise NotOneRule(f"{nodes[node_id].type} gives no signal")

    orders = [n for n in graph.nodes if n.type == "order_intent"]
    if len(orders) != 1:
        raise NotOneRule("not one order")
    sizer = upstream(orders[0].id, "source_node_id")
    if nodes[sizer].type != "position_sizer":
        raise NotOneRule("no sizer")
    head = upstream(sizer, "signal_node_id")
    sells_at_all = config(sizer).get("exit_on_bearish", True) is not False
    enter: list[bool] = []
    leave: list[bool] = []
    settings: dict[str, str] = {}
    for seed in seeds:
        said = signal(seed, head)
        enter += [b and not s for b, s in zip(said.buys, said.sells, strict=True)][WARM_UP:]
        leave += said.sells[WARM_UP:] if sells_at_all else (False,) * (DAYS - WARM_UP)
        settings = dict(said.stops) if sells_at_all else {}
    match text(sizer, "sizing_mode", "percent_of_equity"):
        case "percent_of_equity":
            settings["size"] = text(sizer, "equity_fraction", "0.10")
        case "fixed_qty":
            settings["shares"] = text(sizer, "fixed_quantity")
        case _:
            settings["steps"] = f"{text(sizer, 'tranche_fraction')}/{text(sizer, 'max_equity_fraction')}"
    settings |= {"order": text(orders[0].id, "order_kind", "market"), "policy": graph.execution_policy.value}
    return Behaviour(traded(head), tuple(enter), tuple(leave), {k: _plain(v) for k, v in settings.items()})


_STOPS = {"stop": "stop_loss_pct", "profit": "take_profit_pct", "trail": "trailing_stop_pct"}
