"""Parser, warm-up, look-ahead and fuzz tests for app.workflow.formula."""

from __future__ import annotations

import ast
import inspect
from decimal import Decimal, localcontext

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from app.workflow import formula as formula_module
from app.workflow.formula import (
    MAX_DEPTH,
    MAX_LENGTH,
    MAX_NODES,
    BarColumns,
    FormulaError,
    FormulaErrorCode,
    evaluate,
    evaluate_series,
    parse_formula,
)
from app.workflow.nodes import (
    compute_atr_pct_series,
    compute_ema_series,
    compute_rsi_series,
    compute_sma_series,
)
from tests.quant_samples import walk

D = Decimal
Code = FormulaErrorCode


def bars_from(closes: list[Decimal]) -> BarColumns:
    previous = [closes[0], *closes[:-1]]
    return BarColumns(
        open=previous,
        high=[max(o, c) + D("0.5") for o, c in zip(previous, closes, strict=True)],
        low=[min(o, c) - D("0.25") for o, c in zip(previous, closes, strict=True)],
        close=closes,
        volume=[D(1000 + int(c * 100) % 977) for c in closes],
    )


BARS = bars_from(walk(300, seed=7))


def holds(text: str, bars: BarColumns = BARS) -> bool | None:
    return evaluate(parse_formula(text), bars)


# --- Values -----------------------------------------------------------------


# pandas 3.1.2 on the same path: rolling mean, rolling std(ddof=0), and ewm(adjust=False) seeded
# with the first full mean (alpha 2/21 for ema, 1/14 for rsi).
@pytest.mark.parametrize(
    ("expression", "reference"),
    [
        ("sma(close, 20)", "11508.17"),
        ("stdev(close, 20)", "73.64772087"),
        ("ema(close, 20)", "11477.13758"),
        ("rsi(close, 14)", "46.21027099"),
    ],
)
def test_indicators_match_pandas(expression: str, reference: str) -> None:
    assert holds(f"abs({expression} - {reference}) < 0.00001") is True


def test_indicators_agree_with_the_indicator_node() -> None:
    closes, highs, lows = list(BARS.close), list(BARS.high), list(BARS.low)
    atr = compute_atr_pct_series(highs, lows, closes, 14)
    pairs = [
        ("sma(close, 30)", compute_sma_series(closes, 30)[-1]),
        ("ema(close, 30)", compute_ema_series(closes, 30)[-1]),
        ("rsi(close, 14)", compute_rsi_series(closes, 14)[-1]),
        ("atr(14) / close", atr[-1]),
    ]
    for expression, value in pairs:
        assert holds(f"abs({expression} - {value}) <= 0.00000001") is True, expression


SMALL = BarColumns(
    open=[D(v) for v in (10, 11, 12, 9, 14)],
    high=[D(v) for v in (12, 13, 14, 15, 16)],
    low=[D(v) for v in (8, 9, 10, 7, 12)],
    close=[D(v) for v in (11, 12, 10, 14, 13)],
    volume=[D(v) for v in (100, 200, 0, 400, 1000)],
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("close > 12.5 and volume >= 1000", True),
        ("close > 12.5 and volume > 1000", False),
        ("close > 13 or not close > 13", True),
        ("1 + 2 * 3 - 4 / 2 <= 5 and 1 + 2 * 3 - 4 / 2 >= 5 and close > 0", True),
        ("10 - 3 - 2 <= 5 and 10 - 3 - 2 >= 5 and close > 0", True),
        ("-close[1] < -13", True),
        ("close[1] <= 14 and close[1] >= 14", True),
        ("highest(high, 3) >= 16 and highest(high, 3)[1] <= 15", True),
        ("lowest(low, 3) <= 7 and min(open, close) >= 13 and max(open, close) <= 14", True),
        ("change(close, 2) >= 3 and change(close, 2) <= 3", True),
        ("sma(close, 3) * 3 >= 36.9999 and sma(close, 3) * 3 <= 37.0001", True),
        ("crosses_above(close, open)", False),
        ("crosses_above(close, open)[1]", True),
        ("crosses_below(close, open)", True),
        ("(close > open)[1]", True),
        ("atr(2) >= 6 and atr(2) <= 6", True),
        ("rsi(close, 4) > 62.4 and rsi(close, 4) < 62.6", True),
        ("crosses_above(close, 14)[1]", False),
        ("crosses_above(max(close, 12), 12)[1]", True),
        # The zero-volume bar restarts the average: (14 / 400 + 13 / 1000) / 2.
        ("ema(close / volume, 2) >= 0.024 and ema(close / volume, 2) <= 0.024", True),
        ("close / volume[2] > 0", None),
        ("close > 0 or close / volume[2] > 0", None),
        ("close[5] > 0", None),
        ("sma(close, 6) > 0", None),
    ],
)
def test_hand_computed_values(text: str, expected: bool | None) -> None:
    assert holds(text, SMALL) is expected


def test_flat_prices_give_a_neutral_rsi() -> None:
    flat = bars_from([D(100)] * 30)
    assert holds("rsi(close, 14) >= 50 and rsi(close, 14) <= 50", flat) is True


def test_the_callers_decimal_context_cannot_change_a_signal() -> None:
    parsed = parse_formula("close > sma(close, 50) and stdev(close, 7) > 0.5")
    expected = evaluate_series(parsed, BARS)
    with localcontext() as context:
        context.prec = 3
        assert evaluate_series(parsed, BARS) == expected


# --- Rejections -------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "code", "position"),
    [
        ("__import__('os')", Code.UNEXPECTED_CHARACTER, 11),
        ("__import__(close) > 1", Code.UNKNOWN_NAME, 0),
        ("close > and", Code.UNEXPECTED_TOKEN, 8),
        ("(close > 1", Code.UNEXPECTED_TOKEN, 10),
        ("close.real > 1", Code.UNEXPECTED_CHARACTER, 5),
        ("close[-1] > 1", Code.INVALID_SHIFT, 6),
        ("close[1.5] > 1", Code.INVALID_SHIFT, 6),
        ("close[501] > 1", Code.INVALID_SHIFT, 6),
        ("close", Code.WRONG_TYPE, 0),
        ("", Code.UNEXPECTED_TOKEN, 0),
        ("close >", Code.UNEXPECTED_TOKEN, 7),
        ("close > 1 1", Code.UNEXPECTED_TOKEN, 10),
        ("1 < close < 5", Code.UNEXPECTED_TOKEN, 10),
        ("close = 1", Code.UNEXPECTED_CHARACTER, 6),
        ("close > ²", Code.UNEXPECTED_CHARACTER, 8),
        ("sma(close, 0) > 1", Code.INVALID_PERIOD, 11),
        ("sma(close, 501) > 1", Code.INVALID_PERIOD, 11),
        ("sma(close, volume) > 1", Code.INVALID_PERIOD, 11),
        ("sma(close) > 1", Code.WRONG_ARGUMENT_COUNT, 9),
        ("abs(close, 1) > 1", Code.WRONG_ARGUMENT_COUNT, 9),
        ("max(close, open, 1) > 1", Code.WRONG_ARGUMENT_COUNT, 15),
        ("Close > 1", Code.UNKNOWN_NAME, 0),
        ("close > 1 and volume", Code.WRONG_TYPE, 14),
        ("(close > 1) + 1 > 0", Code.WRONG_TYPE, 0),
        ("not close", Code.WRONG_TYPE, 4),
        ("sma(close > 1, 5) > 0", Code.WRONG_TYPE, 4),
        ("1 > 0", Code.NO_MARKET_DATA, 0),
        ("close close", Code.UNEXPECTED_TOKEN, 6),
    ],
)
def test_bad_formulas_are_rejected_with_a_position(text: str, code: Code, position: int) -> None:
    with pytest.raises(FormulaError) as caught:
        parse_formula(text)
    assert (caught.value.code, caught.value.position) == (code, position)


def test_size_limits_reject_the_first_value_past_them() -> None:
    def nested(levels: int) -> str:
        return "(" * (levels - 1) + "close > 1" + ")" * (levels - 1)

    def summed(terms: int) -> str:
        return "+".join(["1"] * terms) + ">close"

    parse_formula(nested(MAX_DEPTH))
    with pytest.raises(FormulaError) as deep:
        parse_formula(nested(MAX_DEPTH + 1))
    assert (deep.value.code, deep.value.position) == (Code.TOO_DEEP, MAX_DEPTH - 1)
    for opener in ("(", "-", "not ", "abs("):
        with pytest.raises(FormulaError) as endless:
            parse_formula(opener * (MAX_LENGTH // len(opener)))
        assert endless.value.code is Code.TOO_DEEP

    # Depth counts nesting, not how many groups stand side by side.
    parse_formula("close > " + " + ".join(["-1"] * (MAX_DEPTH + 2)))

    # n terms need n constants, n - 1 sums, one field and one comparison.
    largest = (MAX_NODES - 1) // 2
    parse_formula(summed(largest))
    with pytest.raises(FormulaError) as big:
        parse_formula(summed(largest + 1))
    assert big.value.code is Code.TOO_MANY_NODES

    padded = "close > 1".ljust(MAX_LENGTH)
    parse_formula(padded)
    with pytest.raises(FormulaError) as long:
        parse_formula(padded + " ")
    assert (long.value.code, long.value.position) == (Code.TOO_LONG, MAX_LENGTH)


def test_bars_must_be_finite_decimals_of_equal_length() -> None:
    good = [D(1), D(2)]
    for bad in ([D(1)], [D(1), D("NaN")], [D(1), 2.0]):
        with pytest.raises(ValueError):
            BarColumns(good, good, good, bad, good)  # type: ignore[arg-type]  # a float on purpose


def test_the_module_never_calls_dynamic_execution() -> None:
    called = {
        node.func.id
        for node in ast.walk(ast.parse(inspect.getsource(formula_module)))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert called.isdisjoint({"eval", "exec", "compile", "__import__"})


# --- Properties -------------------------------------------------------------

PERIOD = st.integers(1, 6)
LEAF = st.one_of(
    st.sampled_from(["open", "high", "low", "close", "volume"]),
    st.integers(0, 200).map(str),
    st.just("1.50"),
    PERIOD.map(lambda n: f"atr({n})"),
)


def numeric_over(inner: st.SearchStrategy[str]) -> st.SearchStrategy[str]:
    return st.one_of(
        st.tuples(inner, st.sampled_from("+-*/"), inner).map(lambda t: f"({t[0]} {t[1]} {t[2]})"),
        st.tuples(inner, st.sampled_from("+-*/"), LEAF).map(lambda t: f"{t[0]}{t[1]}{t[2]}"),
        inner.map(lambda x: f"-({x})"),
        st.tuples(inner, PERIOD).map(lambda t: f"({t[0]})[{t[1]}]"),
        st.tuples(
            st.sampled_from(["sma", "ema", "rsi", "stdev", "highest", "lowest", "change"]),
            inner,
            PERIOD,
        ).map(lambda t: f"{t[0]}({t[1]},{t[2]})"),
        st.tuples(st.sampled_from(["min", "max"]), inner, inner).map(
            lambda t: f"{t[0]}({t[1]}, {t[2]})"
        ),
        inner.map(lambda x: f"abs({x})"),
    )


NUMBERS = st.recursive(LEAF, numeric_over, max_leaves=5)
COMPARISONS = st.one_of(
    st.tuples(NUMBERS, st.sampled_from(["<", "<=", ">", ">="]), NUMBERS).map(" ".join),
    st.tuples(st.sampled_from(["crosses_above", "crosses_below"]), NUMBERS, NUMBERS).map(
        lambda t: f"{t[0]}({t[1]}, {t[2]})"
    ),
)
CONDITIONS = st.recursive(
    COMPARISONS,
    lambda inner: st.one_of(
        st.tuples(inner, st.sampled_from(["and", "or"]), inner).map(" ".join),
        inner.map(lambda x: f"not ({x})"),
        st.tuples(inner, PERIOD).map(lambda t: f"({t[0]})[{t[1]}]"),
    ),
    max_leaves=3,
).map(lambda text: f"{text} and close > 0")


def accepted(text: str) -> formula_module.Formula | None:
    try:
        return parse_formula(text)
    except FormulaError as error:
        assert error.code in {Code.TOO_DEEP, Code.TOO_MANY_NODES, Code.TOO_LONG}, text
        return None


@settings(max_examples=300, deadline=None)
@given(CONDITIONS)
def test_canonical_text_parses_to_the_same_tree(text: str) -> None:
    parsed = accepted(text)
    if parsed is not None and len(parsed.text) <= MAX_LENGTH:
        assert parse_formula(parsed.text) == parsed


@settings(max_examples=200, deadline=None)
@given(CONDITIONS, st.integers(0, 10**6), st.integers(1, 59))
def test_no_formula_reads_a_future_bar(text: str, seed: int, cut: int) -> None:
    parsed = accepted(text)
    if parsed is None:
        return
    past, other = walk(60, seed=seed), walk(60, seed=seed + 1)
    whole = evaluate_series(parsed, bars_from(past))
    rewritten = evaluate_series(parsed, bars_from(past[:cut] + [v * 3 for v in other[cut:]]))
    assert rewritten[:cut] == whole[:cut]
    # The single-bar answer used live equals the series used over history.
    assert evaluate(parsed, bars_from(past[:cut])) == whole[cut - 1]


@settings(max_examples=200, deadline=None)
@given(CONDITIONS.filter(lambda text: "/" not in text), st.integers(0, 10**6))
@example("close > sma(close,50) and volume > 2*sma(volume,20)[1]", 1)
@example("crosses_above(ema(close,12), ema(close,26))[3] and rsi(atr(3)[2],5) > 1", 1)
def test_warm_up_is_exactly_the_first_ready_bar(text: str, seed: int) -> None:
    parsed = accepted(text)
    if parsed is None:
        return
    ready = evaluate_series(parsed, bars_from(walk(parsed.warm_up + 2, seed=seed)))
    assert ready[: parsed.warm_up - 1] == [None] * (parsed.warm_up - 1)
    assert None not in ready[parsed.warm_up - 1 :]


def test_required_warm_up_of_the_example() -> None:
    parsed = parse_formula("close>sma(close,50) and volume>2*sma(volume,20)[1]")
    assert parsed.warm_up == 50
    assert parsed.text == "close > sma(close, 50) and volume > 2 * sma(volume, 20)[1]"
    assert not parsed.uses_all_history
    assert parse_formula("ema(close, 5) > 0").uses_all_history


@settings(max_examples=3000, deadline=None)
@given(
    st.one_of(
        st.text(max_size=80),
        st.text(alphabet="closevumarin ()[]<>=+-*/,.0123456789_'\n", max_size=80),
        st.lists(
            st.sampled_from(
                ["close", "volume", "sma", "rsi", "atr", "min", "abs", "crosses_above", "and", "or", "not", "(", ")", "[", "]", ",", "<", "<=", ">", ">=", "+", "-", "*", "/", "1", "20", "0.5", "501"]
            ),
            max_size=25,
        ).map(" ".join),
    )
)
def test_fuzzed_text_parses_or_fails_inside_the_text(text: str) -> None:
    try:
        parsed = parse_formula(text)
    except FormulaError as error:
        assert 0 <= error.position <= len(text)
        return
    assert evaluate(parsed, SMALL) in {True, False, None}
