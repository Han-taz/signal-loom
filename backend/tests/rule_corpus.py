"""Generated requests with the rule that each one asks for, written as code (P.1).

A `Case` holds what a person types about a strategy and the `Rule` that has to come out. The rule is
made here from the same random choices as the words and never from the words. `judge` compares it
with what the app offers, by running both on random prices.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from itertools import combinations
from typing import Any, Literal

from app.workflow.compiler import compile_strategy_spec
from app.workflow.models import WorkflowGraph
from app.workflow.strategy_spec import StrategySpec
from tests.rule_lab import Behaviour, Rule, When, graph_behaviour

SEEDS = (1, 2, 3)
Json = dict[str, Any]

# -- the strategies that are edited --------------------------------------------------------------

NAMES = {
    "KRX:069500": "KODEX 200", "KRX:000660": "SK하이닉스", "KRX:005930": "삼성전자", "KRX:035420": "네이버",
    "KRX:005380": "현대차", "NASDAQ:NVDA": "엔비디아", "NASDAQ:TSLA": "테슬라", "NASDAQ:AAPL": "애플",
    "NASDAQ:MSFT": "마이크로소프트", "KRX:035720": "카카오", "NASDAQ:GOOGL": "구글", "NASDAQ:AMZN": "아마존",
}  # fmt: skip

_FORMULAS = {"volume/": "volume_ratio", "value/": "traded_value_ratio", "change": "day_change_pct", "gap": "gap_pct", "down": "down_days", "up": "up_days"}


def _split(name: str) -> tuple[str, int]:
    head = name.rstrip("0123456789")
    return head, int(name[len(head) :] or 0)


def _spec_condition(when: When) -> Json:
    operator, right = when.operator, when.right
    if when.left == "close" and isinstance(right, str):
        kind, period = _split(right)
        return {"kind": "price_vs_indicator", "indicator": kind, "period": period, "operator": operator}
    kind, period = _split(when.left)
    if isinstance(right, str):
        second, length = _split(right)
        return {
            "kind": "indicator_cross", "indicator": kind, "period": period, "secondary_indicator": second,
            "secondary_period": length, "operator": operator,
        }  # fmt: skip
    level = str(period) if kind in {"down", "up"} else str(right)
    return {
        "kind": "indicator_threshold", "indicator": _FORMULAS.get(kind, kind), "period": period or 2,
        "operator": operator, "threshold": level,
    }  # fmt: skip


def graph_of(rule: Rule) -> WorkflowGraph:
    """The graph of a rule, made by the compiler and not by the reader of sentences."""
    exchange, ticker = rule.symbol.split(":")
    tied = [w for w in rule.sells if w.operator in _FLIPS and w.flipped() in (*rule.buys, *rule.only)]
    own = [w for w in rule.sells if w not in tied]
    exits: Json = {}
    if own:
        exits["signal_exit"] = _spec_condition(own[0])
    if any(w.flipped() in rule.buys for w in tied):
        exits["exit_on_entry_false"] = True
    guard = {"stop_loss_pct": rule.stop, "take_profit_pct": rule.profit, "trailing_stop_pct": rule.trail}
    sizing: Json = {"mode": "percent_of_equity", "equity_fraction": rule.size}
    if rule.steps:
        sizing = {"mode": "tranche_of_equity", "tranche_fraction": rule.steps[0], "max_equity_fraction": rule.steps[1]}
    elif rule.shares:
        sizing = {"mode": "fixed_qty", "fixed_quantity": rule.shares}
    regime = None
    if rule.only:
        market = rule.only[0]
        kind, period = _split(str(market.right))
        place, code = market.of.split(":")
        leaves = any(w.flipped() == market for w in tied)
        regime = {
            "benchmark_symbol": {"exchange": place, "ticker": code}, "indicator": kind, "period": period,
            "on_fail": "exit_all" if leaves else "pause_buys",
        }  # fmt: skip
    spec = StrategySpec.model_validate(
        {
            "id": "corpus-rule", "name": f"{NAMES.get(rule.symbol, ticker)} 규칙", "symbol": {"exchange": exchange, "ticker": ticker},
            "entry": {"logic": rule.how, "conditions": [_spec_condition(w) for w in rule.buys]},
            "exit": exits or None, "regime_filter": regime, "order_kind": rule.order,
            "position_guard": {**guard, "reentry_cooldown_bars": rule.wait} if any(guard.values()) else None,
            "sizing": sizing, "execution_policy": rule.policy,
        }
    )  # fmt: skip
    return compile_strategy_spec(spec)


_FLIPS = {"gt", "gte", "lt", "lte"}
_ABOVE_150 = When("close", "gt", "sma150")

BASES: dict[str, Rule] = {
    "hold": Rule("KRX:069500", (_ABOVE_150,), sells=(_ABOVE_150.flipped(),)),
    "hold-stops": Rule("KRX:069500", (_ABOVE_150,), sells=(_ABOVE_150.flipped(),), stop="0.05", profit="0.12", size="0.1"),
    "rsi": Rule("KRX:000660", (When("rsi14", "lte", 30),), sells=(When("rsi14", "gte", 70),), stop="0.05", size="0.1"),
    "dip": Rule("NASDAQ:NVDA", (When("drawdown_pct20", "lte", -0.07),), stop="0.06", profit="0.15", size="0.05"),
    "cross": Rule("KRX:005930", (When("sma5", "crosses_above", "sma20"),), sells=(When("sma5", "crosses_below", "sma20"),), size="0.15"),
    "rsi-trend": Rule("KRX:005930", (When("rsi14", "lte", 40), When("close", "gt", "sma200")), sells=(When("rsi14", "gte", 70),), trail="0.08"),
    "breakout": Rule("NASDAQ:TSLA", (When("close", "gt", "donchian_high20"),), sells=(When("close", "lt", "donchian_low10"),), trail="0.07", size="0.05"),
    "bands": Rule("NASDAQ:AAPL", (When("close", "lte", "bollinger_lower20"),), sells=(When("close", "gte", "bollinger_upper20"),)),
    "steps": Rule("NASDAQ:NVDA", (When("drawdown_pct20", "lte", -0.05),), only=(When("close", "gt", "sma200", of="AMEX:SPY"),), stop="0.07", steps=("0.05", "0.3")),
    "streak": Rule("KRX:035420", (When("down3", "gte", 1),), profit="0.05", stop="0.03"),
    "macd": Rule("NASDAQ:MSFT", (When("macd_hist12", "gt", 0),), sells=(When("macd_hist12", "lt", 0),), shares="10"),
    "volume": Rule("KRX:005380", (When("volume/20", "gte", 2), When("close", "gt", "sma20")), sells=(When("close", "lt", "sma20"),), stop="0.07"),
    "either": Rule("KRX:000660", (When("rsi14", "lte", 30), When("down4", "gte", 1)), how="any", profit="0.1"),
}  # fmt: skip


def rewired(rule: Rule) -> WorkflowGraph:
    """The same rule in the wiring that an editor or a model gives it: separate blocks for buying and selling."""
    graph = graph_of(rule)
    names = {n.id: f"b{i}" for i, n in enumerate(graph.nodes)}
    text = graph.model_dump_json()
    for old in sorted(names, key=len, reverse=True):
        text = text.replace(f'"{old}"', f'"{names[old]}"')
    return WorkflowGraph.model_validate_json(text)


# -- words -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Phrase:
    """A condition as people say it. The endings are "면", "때", "때만" and "때도"."""

    when: When
    words: str
    ends: tuple[str, str, str, str]

    def if_(self) -> str:
        return self.words + self.ends[0]

    def time(self) -> str:
        return self.words + self.ends[1]

    def only(self) -> str:
        return self.words + self.ends[2]

    def also(self) -> str:
        return self.words + self.ends[3]


_BE = ("면", "일 때", "일 때만", "일 때도")
_FALL = ("지면", "질 때", "질 때만", "질 때도")
_PASS = ("으면", "을 때", "을 때만", "을 때도")
_DO = ("하면", "할 때", "할 때만", "할 때도")

Side = Literal["buy", "sell"]


def condition(rng: random.Random, side: Side) -> Phrase:
    """A sensible condition for one side, with one of the ways to say it."""
    buy = side == "buy"
    kinds = ["rsi", "line", "line", "streak", "volume", "dip", "high", "band", "cross", "disparity"] if buy else ["rsi", "line", "line", "low", "band", "cross"]
    kind = rng.choice(kinds)
    period = rng.choice((5, 10, 20, 50, 60, 100, 120, 200))
    match kind:
        case "rsi":
            level = rng.choice((20, 25, 28, 35, 40)) if buy else rng.choice((60, 65, 72, 75, 80))
            word, sign = rng.choice((("이하", "lte"), ("아래", "lt"), ("미만", "lt")) if buy else (("이상", "gte"), ("위", "gt"), ("초과", "gt")))
            head = rng.choice(("RSI ", "RSI가 ", "rsi ", "rsi가 "))
            if not buy and rng.random() < 0.3:
                return Phrase(When("rsi14", "gt", level), f"{head}{level} 넘", _PASS)
            return Phrase(When("rsi14", sign, level), f"{head}{level} {word}", _BE)
        case "line":
            above = buy if rng.random() < 0.8 else not buy
            head = rng.choice(("", "종가가 ", "주가가 ", "가격이 "))
            line = rng.choice((f"{period}일선", f"{period}일 이평선", f"{period}일 이동평균선"))
            if not above and rng.random() < 0.4:
                return Phrase(When("close", "lt", f"sma{period}"), f"{head}{line} 아래로 떨어", _FALL)
            return Phrase(When("close", "gt" if above else "lt", f"sma{period}"), f"{head}{line} {'위' if above else '아래'}", _BE)
        case "streak":
            days = rng.choice((2, 3, 4, 5))
            return Phrase(When(f"down{days}", "gte", 1), f"{days}일 연속 떨어", _FALL)
        case "volume":
            times = rng.choice((2, 3))
            return Phrase(When("volume/20", "gte", times), f"거래량이 20일 평균의 {times}배 {rng.choice(('넘', '이상'))}", _PASS) if False else Phrase(When("volume/20", "gte", times), f"거래량이 20일 평균의 {times}배 이상", _BE)
        case "dip":
            fall = rng.choice((5, 8, 10, 12))
            return Phrase(When("drawdown_pct20", "lte", float(Decimal(-fall) / 100)), f"20일 고점보다 {fall}% 떨어", _FALL)
        case "high":
            return Phrase(When("close", "gt", f"donchian_high{period}"), f"{period}일 신고가 돌파", _DO)
        case "low":
            return Phrase(When("close", "lt", f"donchian_low{period}"), f"{period}일 최저가를 깨", ("면", "질 때", "질 때만", "질 때도"))
        case "band":
            name, sign = ("하단", "lte") if buy else ("상단", "gte")
            return Phrase(When("close", sign, f"bollinger_{'lower' if buy else 'upper'}20"), f"볼린저밴드 {name}에 닿", _PASS)
        case "cross":
            fast, slow = rng.choice(((5, 20), (10, 60), (20, 120), (50, 200)))
            word = rng.choice(("상향 돌파", "골든크로스") if buy else ("하향 돌파", "데드크로스"))
            joint = "을 " if "돌파" in word else " "
            return Phrase(When(f"sma{fast}", "crosses_above" if buy else "crosses_below", f"sma{slow}"), f"{fast}일선이 {slow}일선{joint}{word}", _DO)
    gap = rng.choice((3, 5, 8))
    return Phrase(When(f"disparity_pct{period}", "lte", float(Decimal(-gap) / 100)), f"{period}일 이격도 -{gap}% 이하", _BE)


_MARKETS = {
    "AMEX:SPY": ("S&P500", "s&p 500", "미국 시장"),
    "KRX:069500": ("코스피200", "코스피"),
    "NASDAQ:QQQ": ("나스닥100", "나스닥"),
}


def market(rng: random.Random, traded: str) -> tuple[When, str]:
    code = rng.choice([m for m in _MARKETS if m != traded])
    period = rng.choice((50, 120, 200))
    return When("close", "gt", f"sma{period}", of=code), f"{rng.choice(_MARKETS[code])}이 {period}일선"


# -- edits -------------------------------------------------------------------------------------------

Change = Callable[[Rule], Rule]


@dataclass(frozen=True)
class Edit:
    """One request. `change` is None when nothing may be offered for it."""

    text: str
    change: Change | None
    slot: str
    # Asking which rule is meant is right as well.
    may_ask: bool = False


def _percent(n: int | str) -> str:
    return f"{Decimal(n) / 100:f}"


def _unit(rng: random.Random) -> str:
    return rng.choice(("%", "%", "프로", "퍼센트", " %"))


def _please(rng: random.Random, *stems: str) -> str:
    return rng.choice(stems) + rng.choice(("줘", "줘", "주세요", "줘요", " 줘"))


def set_stop(rng: random.Random, rule: Rule) -> Edit:
    n = rng.choice([v for v in (3, 4, 6, 8, 9, 10) if _percent(v) != rule.stop])
    u = _unit(rng)
    text = rng.choice(
        (f"손절 {n}{u}로 {_please(rng, '바꿔', '해')}", f"손절 {n}{u} {_please(rng, '걸어', '넣어', '추가해')}", f"손절은 {n}{u}로 {_please(rng, '해')}",
         f"산 가격보다 {n}{u} 떨어지면 팔아{rng.choice(('', '줘'))}", f"{n}{u} 떨어지면 손절해줘", f"손절 -{n}{u} {_please(rng, '붙여')}")
    )  # fmt: skip
    return Edit(text, lambda r: replace(r, stop=_percent(n)), "stop")


def set_profit(rng: random.Random, rule: Rule) -> Edit:
    n = rng.choice([v for v in (8, 10, 14, 18, 25, 30) if _percent(v) != rule.profit])
    u = _unit(rng)
    text = rng.choice(
        (f"익절 {n}{u}로 {_please(rng, '바꿔', '해')}", f"익절 {n}{u} {_please(rng, '걸어', '넣어', '추가해')}", f"{n}{u} 오르면 팔아{rng.choice(('', '줘'))}",
         f"{n}{u} 먹으면 팔게 {_please(rng, '해')}", f"수익 {n}{u} 나면 팔아줘", f"{n}{u} 오르면 익절해줘")
    )  # fmt: skip
    return Edit(text, lambda r: replace(r, profit=_percent(n)), "profit")


def set_trail(rng: random.Random, rule: Rule) -> Edit:
    n = rng.choice([v for v in (5, 6, 9, 10, 12) if _percent(v) != rule.trail])
    u = _unit(rng)
    text = rng.choice(
        (f"추적 손절 {n}{u} {_please(rng, '추가해', '넣어', '걸어')}", f"트레일링 스탑 {n}{u}로 {_please(rng, '해', '바꿔')}", f"고점 대비 {n}{u} 빠지면 팔아줘")
    )
    return Edit(text, lambda r: replace(r, trail=_percent(n)), "trail")


def set_size(rng: random.Random, rule: Rule) -> Edit:
    n = rng.choice([v for v in (3, 7, 12, 18, 25, 30) if _percent(v) != rule.size])
    u = _unit(rng)
    text = rng.choice((f"비중 {n}{u}로 {_please(rng, '바꿔', '해')}", f"비중을 {n}{u}로 {_please(rng, '바꿔')}", f"비중은 {n}{u}로 해줘", f"투자 비중 {n}{u}로 {_please(rng, '맞춰')}"))
    return Edit(text, None if rule.steps else lambda r: replace(r, size=_percent(n), shares=None), "size")


_STOP_NAMES = {"stop": "손절", "profit": "익절", "trail": "추적 손절"}


def drop_stop(rng: random.Random, rule: Rule) -> Edit | None:
    present = [k for k in _STOP_NAMES if getattr(rule, k)]
    if not present:
        return None
    key = rng.choice(present)
    name = _STOP_NAMES[key]
    text = rng.choice((f"{name} 없애줘", f"{name}은 빼줘", f"{name} 조건 지워줘", f"{name} 삭제해줘", f"{name}은 필요 없어"))
    return Edit(text, lambda r: replace(r, **{key: None}), key)


def drop_all_stops(rng: random.Random, rule: Rule) -> Edit | None:
    if not (rule.stop and rule.profit):
        return None
    text = rng.choice(("손절이랑 익절 다 없애줘", "손절과 익절 모두 빼줘", "손절 익절 둘 다 삭제해줘", "손절도 익절도 없애줘"))
    return Edit(text, lambda r: replace(r, stop=None, profit=None), "stop+profit")


def drop_sale(rng: random.Random, rule: Rule) -> Edit | None:
    if not rule.sells:
        return None
    name = {"rsi14": "RSI", "macd_hist12": "MACD"}.get(rule.sells[0].left)
    if name is None or rng.random() < 0.6:
        text = rng.choice(("매도 조건 없애줘", "파는 조건 다 빼줘", "매도 규칙 전부 삭제", "파는 조건 지워줘", "매도 조건은 없애고 계속 들고 있게 해줘", "팔지 마. 매도 규칙 전부 삭제"))
        return Edit(text, lambda r: replace(r, sells=(), stop=None, profit=None, trail=None), "sells", may_ask=True)
    text = rng.choice((f"{name} 매도 없애줘", f"{name} 매도 조건 빼줘", f"{name}로 파는 조건 삭제해줘"))
    return Edit(text, lambda r: replace(r, sells=()), "sells")


def add_sale(rng: random.Random, rule: Rule) -> Edit:
    p = condition(rng, "sell")
    text = rng.choice((f"{p.if_()} 팔아줘", f"{p.if_()} 파는 조건 추가해줘", f"{p.time()} 팔게 해줘", f"{p.if_()} 파는 것도 추가해줘", f"{p.also()} 팔아줘"))
    return Edit(text, _with_sale(p.when), "sells", may_ask=True)


def _measure(w: When) -> tuple[str, str]:
    """What a condition looks at, without the numbers: the RSI, the price and an average."""
    return _split(w.left)[0], _split(w.right)[0] if isinstance(w.right, str) else ""


def _same_number(w: When, new: When) -> bool:
    """True for two levels of one measure, such as RSI 30 and RSI 35. The new one replaces the old one."""
    return _measure(w) == _measure(new) and isinstance(new.right, int | float) and (w.left == new.left or w.left.startswith(("down", "up")))


def _with_sale(new: When) -> Change:
    def change(rule: Rule) -> Rule:
        kept = [w for w in rule.sells if not _same_number(w, new)]
        return replace(rule, sells=(*kept, *([new] if new not in kept else [])))

    return change


def swap_sale(rng: random.Random, rule: Rule) -> Edit | None:
    p = condition(rng, "sell")
    text = rng.choice((f"파는 조건을 {p.time()}로 바꿔줘", f"매도 조건을 {p.time()}로 변경해줘", f"파는 조건 말고 {p.if_()} 팔게 바꿔줘"))
    return Edit(text, lambda r: replace(r, sells=(p.when,)), "sells", may_ask=True)


def add_filter(rng: random.Random, rule: Rule) -> Edit | None:
    if rule.how == "any":
        return None
    p = condition(rng, "buy")
    text = rng.choice((f"{p.only()} 사게 해줘", f"{p.only()} 사는 조건 추가해줘", f"{p.if_()} 사는 조건을 추가해줘", f"{p.only()} 사도록 해줘"))
    return Edit(text, _with_filter(p.when), "buys", may_ask=True)


def _with_filter(new: When) -> Change:
    def change(rule: Rule) -> Rule:
        same = [w for w in rule.buys if _same_number(w, new)]
        return replace(rule, buys=(*(w for w in rule.buys if w not in same), new))

    return change


def add_option(rng: random.Random, rule: Rule) -> Edit | None:
    if len(rule.buys) > 1 and rule.how == "all":
        return None
    p = condition(rng, "buy")
    text = rng.choice((f"{p.also()} 사게 해줘", f"{p.also()} 사줘", f"{p.if_()} 사는 것도 OR 조건으로 추가해줘", f"또는 {p.if_()} 사게 해줘"))
    return Edit(text, lambda r: replace(r, buys=(*r.buys, p.when), how="any"), "buys", may_ask=True)


def swap_buy(rng: random.Random, rule: Rule) -> Edit:
    p = condition(rng, "buy")
    text = rng.choice((f"사는 조건을 {p.time()}로 바꿔줘", f"매수 조건을 {p.time()}로 변경해줘", f"사는 조건 말고 {p.if_()} 사게 바꿔줘"))
    return Edit(text, lambda r: replace(r, buys=(p.when,), how="all"), "buys", may_ask=True)


def add_market(rng: random.Random, rule: Rule) -> Edit | None:
    if rule.only:
        return None
    when, words = market(rng, rule.symbol)
    text = rng.choice((f"{words} 위일 때만 사게 해줘", f"{words} 아래면 사지 마", f"{words} 아래면 아예 사지 말아줘", f"{words} 밑이면 매수 멈춰줘", f"{words} 위일 때만 사는 조건 추가해줘"))
    return Edit(text, lambda r: replace(r, only=(when,)), "only")


def drop_market(rng: random.Random, rule: Rule) -> Edit | None:
    if not rule.only:
        return None
    return Edit(rng.choice(("시장 조건 없애줘", "S&P500 조건은 빼줘", "시장 필터 삭제해줘")), lambda r: replace(r, only=()), "only")


def change_line(rng: random.Random, rule: Rule) -> Edit | None:
    lines = {w.right for w in (*rule.buys, *rule.sells) if w.left == "close" and str(w.right).startswith("sma")}
    if len(lines) != 1:
        return None
    old = _split(str(lines.pop()))[1]
    new = rng.choice([p for p in (30, 60, 90, 120, 180) if p != old])

    def change(rule: Rule) -> Rule:
        def on(w: When) -> When:
            return replace(w, right=f"sma{new}") if w.right == f"sma{old}" else w

        return replace(rule, buys=tuple(map(on, rule.buys)), sells=tuple(map(on, rule.sells)))

    text = rng.choice((f"{old}일선 말고 {new}일선으로 바꿔줘", f"{old}일선을 {new}일선으로 바꿔줘", f"{old}일선 대신 {new}일선으로 해줘", f"이동평균 기간을 {new}일로 바꿔줘"))
    return Edit(text, change, "line")


def change_level(rng: random.Random, rule: Rule) -> Edit | None:
    rsi = [w for w in rule.buys if w.left == "rsi14"]
    if not rsi:
        return None
    old = rsi[0]
    new = rng.choice([n for n in (22, 27, 33, 37) if n != old.right])
    text = rng.choice((f"RSI {old.right} 말고 {new} 아래면 사게 해줘", f"RSI {new} 이하면 사게 바꿔줘", f"RSI {new} 이하에서 사게 해줘"))
    return Edit(text, lambda r: replace(r, buys=tuple(When("rsi14", "lte", new) if w == old else w for w in r.buys)), "buys")


def change_stock(rng: random.Random, rule: Rule) -> Edit:
    code = rng.choice([c for c in NAMES if c != rule.symbol])
    name = NAMES[code]
    text = rng.choice((f"{name} 주식으로 바꿔줘", f"종목을 {name}로 바꿔줘", f"{name}로 바꿔줘", f"{NAMES[rule.symbol]} 말고 {name}로 해줘"))
    return Edit(text, lambda r: replace(r, symbol=code), "symbol")


def change_run(rng: random.Random, rule: Rule) -> Edit:
    if rng.random() < 0.5:
        return Edit(rng.choice(("신호만 보내줘", "주문은 하지 말고 알림만 줘", "신호만 받을래")), lambda r: replace(r, policy="DRY_RUN"), "policy")
    return Edit(rng.choice(("지정가로 바꿔줘", "지정가 주문으로 해줘")), lambda r: replace(r, order="limit"), "order")


def contradiction(rng: random.Random, rule: Rule) -> Edit:
    """Buying and selling on the same state, which can never buy."""
    while (p := condition(rng, "buy")).when.operator.startswith("crosses") or p.when.left.startswith(("down", "volume")):
        pass
    text = rng.choice((f"{p.only()} 사고 {p.if_()} 무조건 다 팔아줘", f"{p.time()} 사고 {p.time()} 팔아줘", f"{p.only()} 사고 {p.if_()} 전부 팔아"))
    return Edit(text, None, "buys+sells")


EDITS = (
    set_stop, set_profit, set_trail, set_size, drop_stop, drop_all_stops, drop_sale, drop_sale, add_sale, add_sale, swap_sale,
    add_filter, add_filter, add_option, swap_buy, add_market, add_market, drop_market, change_line, change_level, change_stock,
    change_run, contradiction,
)  # fmt: skip


@dataclass(frozen=True)
class Case:
    base: str
    text: str
    edits: tuple[Edit, ...]

    @property
    def rule(self) -> Rule:
        return BASES[self.base]

    def wanted(self, edits: Iterable[Edit] | None = None) -> Rule | None:
        rule = self.rule
        for edit in self.edits if edits is None else edits:
            if edit.change is None:
                return None
            rule = edit.change(rule)
        return rule


def edit_cases(seed: int, count: int) -> list[Case]:
    """`count` different requests, two in five with more than one part."""
    rng = random.Random(seed)
    found: dict[tuple[str, str], Case] = {}
    while len(found) < count:
        base = list(BASES)[len(found) % len(BASES)]
        rule = BASES[base]
        parts: list[Edit] = []
        for make in rng.sample(EDITS, rng.choice((1, 1, 1, 2, 3))):
            edit = make(rng, rule)
            taken = {s for p in parts for s in p.slot.split("+")}
            if edit is not None and not taken & set(edit.slot.split("+")) and not (parts and edit.change is None):
                parts.append(edit)
                if edit.change is None or edit.slot in {"sells", "symbol", "line"}:
                    break  # What such a request means depends on the other parts.
        if parts:
            text = rng.choice((", ", ". ", " 그리고 ")).join(p.text for p in parts)
            found.setdefault((base, text), Case(base, text, tuple(parts)))
    return list(found.values())


# -- new strategies ------------------------------------------------------------------------------


@dataclass(frozen=True)
class NewCase:
    text: str
    wanted: Rule


def new_cases(seed: int, count: int) -> list[NewCase]:
    rng = random.Random(seed)
    found: dict[str, NewCase] = {}
    while len(found) < count:
        code = rng.choice(list(NAMES))
        rule = Rule(code, ())
        buy = condition(rng, "buy")
        rule = replace(rule, buys=(buy.when,))
        words = [NAMES[code] + rng.choice(("", "", "가" if code != "KRX:069500" else ""))]
        if rng.random() < 0.3:
            when, text = market(rng, code)
            rule = replace(rule, only=(when,))
            words.append(f"{text} 위{rng.choice(('이고', '일 때만'))}")
        size = ""
        if rng.random() < 0.6:
            n = rng.choice((3, 5, 10, 25))
            size, rule = f"{n}% ", replace(rule, size=_percent(n))
        words.append(f"{rng.choice((buy.if_(), buy.time()))} {size}{rng.choice(('사고', '매수하고'))}")
        if rng.random() < 0.5:
            sell = condition(rng, "sell")
            while sell.when.left == buy.when.left and _measure(sell.when) == _measure(buy.when):
                sell = condition(rng, "sell")
            rule = replace(rule, sells=(sell.when,))
            words.append(f"{sell.if_()} 팔고")
        n = rng.choice((3, 5, 7))
        rule = replace(rule, stop=_percent(n))
        words.append(rng.choice((f"손절 {n}%", f"{n}% 떨어지면 손절")))
        if rng.random() < 0.4:
            n = rng.choice((10, 15, 20))
            rule = replace(rule, profit=_percent(n))
            words.append(f"익절 {n}%")
        found.setdefault(" ".join(words), NewCase(" ".join(words), rule))
    return list(found.values())


# -- the verdict -----------------------------------------------------------------------------------

Verdict = Literal["exact", "partly", "refused", "wrong"]


@dataclass(frozen=True)
class Judged:
    verdict: Verdict
    why: str = ""


def judge(case: Case, offered: WorkflowGraph | None, said_missing: Sequence[str]) -> Judged:
    """Compare what is offered with the request. `said_missing` are the parts the answer says it left out."""
    if offered is None:
        return Judged("refused")
    got = graph_behaviour(offered, SEEDS)
    whole = case.wanted()
    if whole is not None:
        why = got.differs_from(whole.behaviour(SEEDS))
        if not why:
            return Judged("exact")
    else:
        why = "offers something for a request that cannot be built"
    if said_missing:
        for size in range(len(case.edits) - 1, 0, -1):
            for some in combinations(case.edits, size):
                rule = case.wanted(some)
                if rule is not None and not got.differs_from(rule.behaviour(SEEDS)):
                    return Judged("partly")
    return Judged("wrong", why)


def behaviour_of(rule: Rule) -> Behaviour:
    return rule.behaviour(SEEDS)
