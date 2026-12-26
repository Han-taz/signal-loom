"""What a strategy sentence says: groups its words into rules and decides who owns each word (P.1).

`read_sentence` is the only source of a rule-built strategy. Every token ends as read, with the
facts it stands for, or as unread. Nothing else can put a setting into the strategy, so a wish
cannot disappear and a setting cannot appear without a phrase behind it.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import Decimal
from functools import cached_property
from typing import Any, Literal

from app.domain.models import Symbol
from app.workflow.sentence_words import Level, PriceMove, Token, plain_characters, split_words
from app.workflow.strategy_spec import (
    CompareOp,
    IndicatorConditionSpec,
    RegimeFilterSpec,
    SizingSpec,
    StrategySpec,
)

MAX_ENTRY_CONDITIONS = 4

Slot = Literal[
    "symbol", "entry", "entry_logic", "signal_exit", "exit_on_entry_false", "regime", "stop_loss_pct",
    "take_profit_pct", "trailing_stop_pct", "reentry_cooldown_bars", "equity_fraction", "tranche_fraction",
    "max_equity_fraction", "min_drop_between_tranches_pct", "fixed_quantity", "splits", "order_kind", "ai_guard",
]  # fmt: skip


@dataclass(frozen=True)
class Fact:
    """One setting of a strategy. `value` is None for "there is no such setting"."""

    slot: Slot
    value: Any  # Decimal, int, str, bool, Symbol, or a spec model, compared by equality only


_GUARD_SLOTS: tuple[Literal["stop_loss_pct", "take_profit_pct", "trailing_stop_pct"], ...] = (
    "stop_loss_pct",
    "take_profit_pct",
    "trailing_stop_pct",
)
_SIZE_SLOTS: tuple[Slot, ...] = (
    "equity_fraction",
    "tranche_fraction",
    "max_equity_fraction",
    "fixed_quantity",
)


def facts_of(spec: StrategySpec) -> frozenset[Fact]:
    """List everything a strategy does. Settings a sentence may rule out are listed when absent."""
    facts = {
        Fact("symbol", spec.symbol),
        Fact("order_kind", spec.order_kind),
        *(Fact("entry", c) for c in spec.entry.conditions),
    }
    if len(spec.entry.conditions) > 1:
        facts.add(Fact("entry_logic", spec.entry.logic))
    facts.add(Fact("signal_exit", spec.exit.signal_exit if spec.exit else None))
    facts.add(Fact("exit_on_entry_false", bool(spec.exit and spec.exit.exit_on_entry_false)))
    if spec.regime_filter is not None:
        facts.add(Fact("regime", spec.regime_filter))
    guard = spec.position_guard
    facts |= {Fact(slot, getattr(guard, slot, None)) for slot in _GUARD_SLOTS}
    if guard is not None:
        facts.add(Fact("reentry_cooldown_bars", guard.reentry_cooldown_bars))
    for slot in _SIZE_SLOTS:
        if (value := getattr(spec.sizing, slot)) is not None:
            facts.add(Fact(slot, value))
    facts.add(Fact("splits", spec.sizing.mode == "tranche_of_equity"))
    if spec.sizing.mode == "tranche_of_equity":
        facts.add(Fact("min_drop_between_tranches_pct", spec.sizing.min_drop_between_tranches_pct))
    if spec.ai_guard is not None and spec.ai_guard.enabled:
        facts.add(Fact("ai_guard", True))
    return frozenset(facts)


@dataclass(frozen=True)
class Phrase:
    """A token that became part of the strategy, or that only connects such tokens."""

    token: Token
    facts: tuple[Fact, ...] = ()


@dataclass
class SentenceReading:
    """The strategy a sentence describes. Slots keep what the sentence said, not defaults."""

    phrases: list[Phrase]
    unread: list[Token]
    entry: list[IndicatorConditionSpec]
    entry_logic: Literal["all", "any"] = "all"
    values: dict[Slot, Any] = field(default_factory=dict)

    @property
    def regime(self) -> RegimeFilterSpec | None:
        value = self.values.get("regime")
        return value if isinstance(value, RegimeFilterSpec) else None

    @property
    def guards(self) -> dict[str, Decimal]:
        return {s: v for s in _GUARD_SLOTS if (v := self.values.get(s)) is not None}

    def sizing(self) -> SizingSpec | None:
        """The stated size, with defaults for what a split purchase leaves open."""
        if self.values.get("splits"):
            tranche = self.values.get("tranche_fraction") or Decimal("0.10")
            limit = self.values.get("max_equity_fraction") or max(
                tranche, min(Decimal("0.40"), max(tranche * 3, Decimal("0.30")))
            )
            return SizingSpec(mode="tranche_of_equity", tranche_fraction=tranche, max_equity_fraction=limit)
        if (shares := self.values.get("fixed_quantity")) is not None:
            return SizingSpec(mode="fixed_qty", fixed_quantity=shares)
        if (share := self.values.get("equity_fraction")) is not None:
            return SizingSpec(mode="percent_of_equity", equity_fraction=share)
        return None


Cond = IndicatorConditionSpec | PriceMove | RegimeFilterSpec
Join = Literal["", "and", "or"]


@dataclass
class _Group:
    """Conditions and the action they lead to. `joins[i]` stands before `conditions[i]`."""

    action: Token | None
    conditions: list[Token] = field(default_factory=list)
    joins: list[Join] = field(default_factory=list)
    otherwise: bool = False
    after_action: bool = False
    void: bool = False


_OPPOSITE: dict[CompareOp, CompareOp] = {"gt": "lte", "gte": "lt", "lt": "gte", "lte": "gt"}
_CONDITION_KINDS = frozenset({"condition", "move", "regime"})
_RULE_KINDS = _CONDITION_KINDS | {"guard", "guard_label", "action", "weight", "shares", "tranche", "max", "order", "ai"}


def is_cross(condition: IndicatorConditionSpec) -> bool:
    return condition.operator in {"crosses_above", "crosses_below"}


def opposite(condition: IndicatorConditionSpec) -> IndicatorConditionSpec | None:
    """The condition that is true exactly when this one is false; a cross has none."""
    if is_cross(condition):
        return None
    return condition.model_copy(update={"operator": _OPPOSITE[condition.operator]})


def same_condition(condition: IndicatorConditionSpec) -> IndicatorConditionSpec:
    """The one form of a condition that can be written in two ways.

    A price exactly on its average is no real case, so "above" and "at or above" are one rule. Of
    two lines the shorter one comes first.
    """
    if condition.kind == "indicator_threshold":
        return condition
    plain: dict[CompareOp, CompareOp] = {"gte": "gt", "lte": "lt"}
    operator = plain.get(condition.operator, condition.operator)
    second, period = condition.secondary_indicator, condition.secondary_period
    if second is not None and period is not None and (period, second) < (condition.period, condition.indicator):
        turned: dict[CompareOp, CompareOp] = {
            "gt": "lt", "lt": "gt", "crosses_above": "crosses_below", "crosses_below": "crosses_above",
        }  # fmt: skip
        return condition.model_copy(
            update={
                "indicator": second, "period": period, "secondary_indicator": condition.indicator,
                "secondary_period": condition.period, "operator": turned[operator],
            }
        )  # fmt: skip
    return condition.model_copy(update={"operator": operator})


def _natural_side(token: Token) -> Literal["buy", "sell"] | None:
    """The side of a condition in a sentence that names no action, such as "RSI 과매도 전략"."""
    value = token.value
    if isinstance(value, PriceMove):
        return "buy" if value.direction == "down" and value.basis != "purchase" else None
    if not isinstance(value, IndicatorConditionSpec):
        return "buy"
    if value.indicator in {"sma", "ema"}:
        if value.operator == "crosses_below":
            return "sell"
        return "buy" if value.operator in {"gt", "gte", "crosses_above"} else None
    if value.indicator in {"rsi", "disparity_pct"}:
        return "buy" if value.operator in {"lt", "lte"} else "sell"
    if value.indicator in {"bollinger_upper", "donchian_low"}:
        return "sell"
    if value.indicator in {"momentum_pct", "macd_hist"}:
        return "buy" if value.operator in {"gt", "gte"} else "sell"
    return "buy"


def _is_trend(token: Token) -> bool:
    """A state one can hold through, unlike a dip that ends as soon as the price recovers."""
    value = token.value
    return isinstance(value, RegimeFilterSpec) or (
        isinstance(value, IndicatorConditionSpec)
        and value.indicator in {"sma", "ema", "macd_hist"}
        and not is_cross(value)
    )


class _Reader:
    def __init__(self, text: str, tokens: list[Token], *, us: bool, open_strategy: bool = False) -> None:
        # The words are about a strategy that already buys on something.
        self.open_strategy = open_strategy
        self.text = text
        self.tokens = self.name_levels(tokens)
        self.home_market = Symbol.parse("AMEX:SPY" if us else "KRX:069500")
        self.facts: dict[int, list[Fact]] = {}  # by token index; a key means the token is read
        self.void: set[int] = set()
        self.index = {id(token): i for i, token in enumerate(self.tokens)}
        self.reading = SentenceReading([], [], [])
        self.entry_owners: list[Token] = []

    @staticmethod
    def name_levels(tokens: list[Token]) -> list[Token]:
        """In "RSI 30 이하 매수, 70 이상 매도" the second number belongs to the RSI as well.

        In the same way an amount of money is a price after a first price, and "상단" alone is the upper Bollinger band when the sentence names the bands.

        Only a level that follows no unknown word is taken. Without an RSI in the sentence it stays
        a level, which nothing claims, so it is reported as unread.
        """
        named = [
            (i, t.value)
            for i, t in enumerate(tokens)
            if isinstance(t.value, IndicatorConditionSpec) and t.value.indicator == "rsi"
        ]
        found = list(tokens)
        band = next(
            (t.value for t in tokens if isinstance(t.value, IndicatorConditionSpec) and t.value.indicator.startswith("bollinger_")),
            None,
        )
        priced = any(isinstance(t.value, IndicatorConditionSpec) and t.kind == "condition" and t.value.indicator == "price" for t in tokens)
        for i, token in enumerate(tokens):
            if token.kind == "money_level" and priced:
                found[i] = replace(token, kind="condition")
            if token.kind == "band_side" and band is not None:
                # "볼린저밴드 하단에서 사고 상단에서 팔아"
                upper = token.value == "upper"
                condition = band.model_copy(
                    update={
                        "indicator": f"bollinger_{token.value}", "kind": "price_vs_indicator",
                        "operator": "gte" if upper else "lte", "threshold": None,
                    }
                )  # fmt: skip
                found[i] = replace(token, kind="condition", value=condition)
            if not named or not isinstance(token.value, Level):
                continue
            before = next((t for t in reversed(tokens[:i]) if t.kind != "filler"), None)
            if before is not None and before.kind in {"unknown", "price", "order", "level", "not"}:
                continue
            rsi = min(named, key=lambda item: abs(item[0] - i))[1]
            try:
                condition = IndicatorConditionSpec(
                    kind="indicator_threshold", indicator="rsi", period=rsi.period,
                    operator=token.value.operator, threshold=token.value.number,
                )  # fmt: skip
            except ValueError:
                continue
            note = f"지표를 말하지 않은 {token.value.number}은(는) 앞뒤의 RSI로 봤어요."
            found[i] = replace(token, kind="condition", value=condition, note_ko=note)
        return found

    # -- owning tokens ------------------------------------------------------------------------

    def claim(self, token: Token, *facts: Fact) -> bool:
        """Mark a token as read. Refused when a fact contradicts what an earlier phrase said."""
        values = self.reading.values
        if any(f.slot in values and values[f.slot] != f.value for f in facts if f.slot != "entry"):
            return False
        for fact in facts:
            if fact.slot != "entry":
                values[fact.slot] = fact.value
        self.facts.setdefault(self.index[id(token)], []).extend(facts)
        return True

    # -- words that change their neighbour ----------------------------------------------------

    def neighbour(self, at: int, step: int, *, across: frozenset[str] = frozenset({"filler"})) -> int | None:
        i = at + step
        while 0 <= i < len(self.tokens) and self.tokens[i].kind in across:
            i += step
        return i if 0 <= i < len(self.tokens) else None

    def mark_void(self) -> None:
        """A rule next to "아니면", "절반", or a stray percentage does not mean what it says alone."""
        for i, token in enumerate(self.tokens):
            before, after = self.neighbour(i, -1), self.neighbour(i, 1)
            if token.kind == "not" or (token.kind == "else" and before is not None and self.tokens[before].kind in _CONDITION_KINDS):
                target = before if before is not None and self.tokens[before].kind in _RULE_KINDS else None
                if target is None or self.tokens[target].kind == "break":
                    target = after
                if target is not None and self.tokens[target].kind in _RULE_KINDS:
                    self.void.add(target)
                    if after is not None and self.tokens[after].kind == "percent":  # "손절 5% 말고 10%"
                        self.void.add(after)
            elif token.kind in {"part", "percent"}:
                for target in (after, before):
                    if target is None:
                        continue
                    other = self.tokens[target]
                    sells = other.kind in {"guard", "guard_label"} or (other.kind == "action" and other.value == "sell")
                    if sells:
                        self.void.add(target)
                        break
        # "손절/익절 5%/10%": which number belongs to which label is unclear.
        spaces = frozenset({"filler", "break", "and"})
        for i, token in enumerate(self.tokens):
            if token.kind != "guard":
                continue
            before, after = self.neighbour(i, -1, across=spaces), self.neighbour(i, 1, across=spaces)
            loose_label = before is not None and self.tokens[before].kind == "guard_label" and not self.has_condition_before(before)
            loose_level = any(j is not None and self.tokens[j].kind == "percent" for j in (before, after))
            if loose_label or loose_level:
                self.void.add(i)

    def has_condition_before(self, at: int) -> bool:
        before = self.neighbour(at, -1)
        return before is not None and self.tokens[before].kind in _CONDITION_KINDS

    # -- grouping -----------------------------------------------------------------------------

    def groups(self) -> list[_Group]:
        groups: list[_Group] = []
        pending = _Group(None)
        opened: _Group | None = None  # an action that stands before its conditions
        break_at = 0  # conditions of `opened` before the last comma
        join: Join = ""
        otherwise = False
        for i, token in enumerate(self.tokens):
            if token.kind in _CONDITION_KINDS:
                target = opened or pending
                if target.conditions and not join:
                    last = target.conditions[-1]
                    join = "or" if last.joins_or else "and" if last.joins_and else ""
                target.conditions.append(token)
                target.joins.append(join)
                target.void = target.void or i in self.void
                join = ""
            elif token.kind in {"and", "or"}:
                join = "or" if token.kind == "or" else join or "and"
            elif token.kind == "break":
                break_at = len(opened.conditions) if opened else 0
            elif token.kind == "else":
                otherwise = i not in self.void
            elif token.kind in {"action", "guard_label"}:
                if opened is not None and not self.leads(i, False) and 0 < break_at < len(opened.conditions):
                    # "매수는 RSI 30 이하, 200일선 아래면 매도"
                    pending = _Group(None, opened.conditions[break_at:], opened.joins[break_at:])
                    del opened.conditions[break_at:], opened.joins[break_at:]
                if self.leads(i, bool(pending.conditions)):
                    if pending.conditions:
                        groups.append(pending)
                    opened = _Group(token)
                    groups.append(opened)
                else:
                    pending.action = token
                    groups.append(pending)
                    opened = None
                groups[-1].otherwise = otherwise
                groups[-1].void = groups[-1].void or i in self.void
                pending, break_at, join, otherwise = _Group(None), 0, "", False
            elif token.kind not in {"filler", "only", "symbol"}:
                join = ""  # "... 또는 손절 5%, 200일선 위": the word joined something else
        if pending.conditions:
            pending.after_action = any(g.action is not None for g in groups)
            groups.append(pending)
        return groups

    def leads(self, at: int, has_conditions: bool) -> bool:
        """True when the action stands before its conditions, as English and "매수는 ..." do."""
        token = self.tokens[at]
        if has_conditions:
            return False
        i = at + 1
        while i < len(self.tokens) and self.tokens[i].kind in {"filler", "only", "symbol"}:
            i += 1
        follows = i < len(self.tokens) and self.tokens[i].kind in _CONDITION_KINDS
        if not follows:
            return False
        return token.leads or self.is_english(token) or (self.is_labelled and self.is_bare_noun(token))

    @cached_property
    def is_labelled(self) -> bool:
        """True for "매수 RSI 30 이하 매도 RSI 70 이상", which starts with an action and ends with a condition."""
        rules = [t for t in self.tokens if t.kind == "action" or t.kind in _CONDITION_KINDS]
        return bool(rules) and rules[0].kind == "action" and rules[-1].kind in _CONDITION_KINDS

    def is_bare_noun(self, token: Token) -> bool:
        return self.text[token.start : token.end].strip() in {"매수", "매도", "진입", "청산"}

    def is_english(self, token: Token) -> bool:
        return self.text[token.start : token.end].isascii()

    # -- evaluation ---------------------------------------------------------------------------

    def read(self) -> SentenceReading:
        self.mark_void()
        for i, token in enumerate(self.tokens):
            if token.kind == "symbol" and i not in self.void:
                self.claim(token, Fact("symbol", token.value))
        self.settle_plain_values()
        groups = [g for g in self.groups() if not g.void]
        buys = [g for g in groups if g.action is not None and g.action.value == "buy"]
        for group in buys:
            self.read_buy(group)
        rest = [g for g in groups if g.action is None]
        for group in rest:
            self.read_without_action(group)
        for group in groups:
            if group.action is not None and group.action.value == "hold":
                self.read_hold(group, groups)
        for group in groups:
            if group.action is None or group.action.value in {"buy", "hold"}:
                continue
            if group.action.value == "pause":
                self.read_pause(group)
            elif group.action.value != "keep":
                self.read_sell(group)
        for group in groups:
            if group.action is not None and group.action.value == "keep":
                self.read_keep(group)
        self.settle_logic()
        for group in buys:
            if not group.conditions and self.reading.entry:
                assert group.action is not None
                self.claim(group.action)
        self.settle_joints()
        return self.finish()

    def settle_plain_values(self) -> None:
        splits = any(t.kind == "split" for i, t in enumerate(self.tokens) if i not in self.void)
        for i, token in enumerate(self.tokens):
            if i in self.void:
                continue
            if token.kind == "guard":
                assert isinstance(token.value, tuple)
                self.claim(token, Fact(token.value[0], token.value[1]))
            elif token.kind == "no_guard":
                self.claim(token, Fact(token.value, None))  # type: ignore[arg-type]  # a guard field is a slot
            elif token.kind == "order":
                self.claim(token, Fact("order_kind", token.value))
            elif token.kind == "ai":
                self.claim(token, Fact("ai_guard", True))
            elif token.kind == "market_pause":
                pauses = RegimeFilterSpec(benchmark_symbol=self.home_market, period=200)
                self.claim(token, Fact("regime", pauses))
            elif token.kind == "weight" and splits:
                if "씩" in self.text[token.start : token.end]:
                    self.claim(token, Fact("tranche_fraction", token.value))
            elif token.kind == "weight":
                if "fixed_quantity" not in self.reading.values:
                    self.claim(token, Fact("equity_fraction", token.value))
            elif token.kind == "shares" and not splits:
                if "equity_fraction" not in self.reading.values:
                    self.claim(token, Fact("fixed_quantity", token.value))
            elif token.kind in {"tranche", "max"} and splits:
                self.claim(token, Fact("tranche_fraction" if token.kind == "tranche" else "max_equity_fraction", token.value))
            elif token.kind == "split":
                self.claim(token, Fact("splits", True))
        tranche, limit = (self.reading.values.get(s) for s in ("tranche_fraction", "max_equity_fraction"))
        if limit is not None and limit < (tranche or Decimal("0.10")):
            self.release("max_equity_fraction")
        if self.reading.guards or any(t.kind == "move" for t in self.tokens):
            for i, token in enumerate(self.tokens):
                if token.kind == "cooldown" and i not in self.void:
                    self.claim(token, Fact("reentry_cooldown_bars", token.value))

    def release(self, slot: Slot) -> None:
        """Take a setting back, together with the phrases that asked for it."""
        self.reading.values.pop(slot, None)
        for i in [i for i, facts in self.facts.items() if any(f.slot == slot for f in facts)]:
            del self.facts[i]

    def add_entry(self, tokens: list[Token], conditions: list[IndicatorConditionSpec]) -> None:
        for token, condition in zip(tokens, conditions, strict=True):
            if condition not in self.reading.entry:
                if len(self.reading.entry) == MAX_ENTRY_CONDITIONS:
                    continue
                self.reading.entry.append(condition)
            self.claim(token, Fact("entry", condition))
            self.entry_owners.append(token)

    @staticmethod
    def buy_condition(token: Token) -> IndicatorConditionSpec | None:
        """What a condition means for a purchase. A fall is measured from the 20-day high.

        "20일선 뚫고 올라오면 사" buys on the day of the crossing, not on every day above the line.
        """
        value = token.value
        if isinstance(value, IndicatorConditionSpec):
            return value.model_copy(update={"operator": "crosses_above"}) if token.crossing else value
        if not isinstance(value, PriceMove) or value.direction == "up" or value.basis == "purchase":
            return None
        try:
            return IndicatorConditionSpec(
                kind="indicator_threshold", indicator="drawdown_pct", period=value.period or 20,
                operator="lte", threshold=-value.fraction,
            )  # fmt: skip
        except ValueError:
            return None

    def read_entry(self, group: _Group) -> bool:
        """Add the conditions of a purchase. All of them count, or, with 또는, any of them."""
        regimes = [t for t in group.conditions if isinstance(t.value, RegimeFilterSpec)]
        own = [t for t in group.conditions if t not in regimes]
        conditions = [self.buy_condition(t) for t in own]
        found = [c for c in conditions if c is not None]
        if len(found) != len(own):
            return False
        # The first join of a run stands before it, so it connects nothing inside the run.
        joins = [j for i, (t, j) in enumerate(zip(group.conditions, group.joins, strict=True)) if i and t in own and group.conditions[i - 1] in own]
        beside_regime = [j for i, (t, j) in enumerate(zip(group.conditions, group.joins, strict=True)) if i and (t in regimes or group.conditions[i - 1] in regimes)]
        ors = [j == "or" for j in joins]
        if (any(ors) and not all(ors)) or "or" in beside_regime:
            return False
        any_of = bool(ors)
        logic: Literal["all", "any"] = "any" if any_of and all(ors) else "all"
        joined_or = bool(group.joins) and group.joins[0] == "or"
        if self.reading.entry and own and joined_or:  # "골든크로스 매수 또는 RSI 30 이하 매수"
            if not all(ors) or regimes or (self.reading.entry_logic == "all" and len(self.reading.entry) > 1):
                return False
            logic = "any"
        elif self.reading.entry and own:
            restricts = all(t.only for t in own) or group.after_action
            if not restricts or logic == "any" or self.reading.entry_logic == "any":
                return False
        if any(t.value.on_fail != "pause_buys" for t in regimes if isinstance(t.value, RegimeFilterSpec)):
            return False  # "buy while the market falls" is not a filter the engine has
        if any(not self.claim(t, Fact("regime", t.value)) for t in regimes):
            return False
        if logic == "any":
            self.reading.entry_logic = "any"
        self.add_entry(own, found)
        return True

    def read_buy(self, group: _Group) -> None:
        assert group.action is not None
        if group.conditions and self.read_entry(group):
            self.claim(group.action)

    def read_without_action(self, group: _Group) -> None:
        if group.after_action:
            # "... 매수, 200일선 위일 때만": a restriction said after the purchase.
            last_buy = max((i for i, t in enumerate(self.tokens) if t.kind == "action" and t.value in {"buy", "hold"}), default=-1)
            last = max(i for i, t in enumerate(self.tokens) if t.kind in {"action", "guard_label"})
            restricts = all(_natural_side(t) == "buy" and t.kind != "move" for t in group.conditions)
            if restricts and (last == last_buy or all(t.only for t in group.conditions)):
                self.read_entry(group)
            return
        sides = [_natural_side(t) for t in group.conditions]
        for side in ("buy", "sell"):
            picked = [i for i, s in enumerate(sides) if s == side]
            part = _Group(None, [group.conditions[i] for i in picked], [group.joins[i] for i in picked])
            if side == "buy" and part.conditions:
                self.read_entry(part)
            elif part.conditions and self.reading.entry:
                part.joins = ["or"] * len(part.conditions)
                self.read_exit(part)

    def tie_to_entry(self, tokens: list[Token]) -> bool:
        """Sell as soon as the entry condition no longer holds."""
        if not self.reading.entry or any(is_cross(c) for c in self.reading.entry):
            return False
        return self.claim(tokens[0], Fact("exit_on_entry_false", True))

    def read_hold(self, group: _Group, groups: list[_Group]) -> None:
        """Holding ends with its condition only when the sentence ties the two together."""
        action = group.action
        assert action is not None
        if any(t.until for t in group.conditions):  # "RSI 70까지 보유"
            self.read_sell(group)
            return
        leading_only = self.is_english(action) and any(t.kind == "only" for t in self.tokens)
        if group.conditions:
            tied = (leading_only or any(t.only for t in group.conditions)) and not action.endless
            if not self.reading.entry:
                if not self.read_entry(group):
                    return
                if not tied:
                    self.claim(action)
                    return
                self.tie(action, group.conditions, whole_entry=True)
            elif tied and self.tie(action, group.conditions, whole_entry=False):
                for token in group.conditions:
                    self.claim(token)
            return
        position = groups.index(group)
        keeps = any(t.kind == "action" and t.value == "keep" for t in self.tokens)
        previous = next((g for g in reversed(groups[:position]) if g.action is not None and g.action.value == "buy" and g.conditions), None)
        ties = self.tied_conditions(previous) if previous is not None and not action.endless and not keeps else []
        if previous is not None and ties:
            self.tie(action, ties, whole_entry=len(ties) == len(previous.conditions))
        elif self.reading.entry:
            self.claim(action)

    @staticmethod
    def tied_conditions(group: _Group) -> list[Token]:
        """"A이고 B일 때만 C 매수하고 보유": A and B must hold for as long as the stock is held."""
        marked = [i for i, t in enumerate(group.conditions) if t.only and _is_trend(t)]
        if not marked:
            return []
        first = marked[-1]
        while first > 0 and group.joins[first] == "and" and _is_trend(group.conditions[first - 1]):
            first -= 1
        return group.conditions[first : marked[-1] + 1]

    def tie(self, action: Token, tokens: list[Token], *, whole_entry: bool) -> bool:
        regimes = [t for t in tokens if isinstance(t.value, RegimeFilterSpec)]
        own = [t for t in tokens if t not in regimes]
        if whole_entry and own and not self.tie_to_entry([action]):
            return False
        if not whole_entry and own:
            condition = self.buy_condition(own[0])
            exit_when = opposite(condition) if condition is not None and len(own) == 1 else None
            if exit_when is None or not self.claim(action, Fact("signal_exit", exit_when)):
                return False
        return all(self.sell_with_market(t, action) for t in regimes)

    def sell_with_market(self, token: Token, action: Token) -> bool:
        """Turn the market filter into one that also sells."""
        regime = token.value
        assert isinstance(regime, RegimeFilterSpec)
        sells = regime.model_copy(update={"on_fail": "exit_all"})
        current = self.reading.regime
        if current is not None and current.model_copy(update={"on_fail": "exit_all"}) != sells:
            return False
        for facts in self.facts.values():
            facts[:] = [Fact("regime", sells) if f.slot == "regime" else f for f in facts]
        self.reading.values["regime"] = sells
        self.claim(token)
        if Fact("regime", sells) not in self.facts[self.index[id(token)]]:
            self.claim(token, Fact("regime", sells))
        self.claim(action)
        return True

    def read_exit(self, group: _Group) -> bool:
        """Each condition alone sells. The engine has one signal, one of each guard, one market."""
        if len(group.conditions) > 1 and any(j != "or" for j in group.joins[1:]):
            return False
        label = group.action.value if group.action is not None and group.action.kind == "guard_label" else None
        read = True
        for token in group.conditions:
            value = token.value
            if isinstance(value, RegimeFilterSpec):
                read = value.on_fail == "exit_all" and group.action is not None and self.sell_with_market(token, group.action) and read
            elif isinstance(value, PriceMove):
                fact = self.guard_from_move(value, label)
                read = fact is not None and self.claim(token, fact) and read
            else:
                assert isinstance(value, IndicatorConditionSpec)
                read = self.claim(token, Fact("signal_exit", value)) and read
        return read

    @staticmethod
    def guard_from_move(move: PriceMove, label: object) -> Fact | None:
        """"5% 떨어지면 손절", "10% 오르면 팔아", "고점 대비 7% 빠지면 매도"."""
        slot: Slot = (
            "take_profit_pct" if move.direction == "up"
            else "trailing_stop_pct" if move.basis == "high"
            else "stop_loss_pct"
        )  # fmt: skip
        mismatch = (label == "take_profit_pct" and slot == "stop_loss_pct") or (label == "stop_loss_pct" and slot == "take_profit_pct")
        if mismatch or (label == "trailing_stop_pct" and slot != "trailing_stop_pct"):
            return None
        if move.basis == "vague":
            return None  # "많이 빠지면 팔아" names no level, and a stop must not be a guess
        highest = Decimal("2") if slot == "take_profit_pct" else Decimal("0.50")
        if move.period is not None or not Decimal("0.01") <= move.fraction <= highest:
            return None
        return Fact(slot, move.fraction)

    def read_sell(self, group: _Group) -> None:
        action = group.action
        assert action is not None
        if group.conditions:
            moves = [t for t in group.conditions if isinstance(t.value, PriceMove) and t.value.period is not None]
            if moves:  # "20일 고점 대비 10% 하락하면 매도" names its own high, which no guard has
                if len(group.conditions) > 1:
                    return
                condition = self.buy_condition(moves[0])
                if condition is not None and self.claim(moves[0], Fact("signal_exit", condition)):
                    self.claim(action)
                return
            if self.read_exit(group):
                self.claim(action)
            return
        if group.otherwise and self.reading.entry:  # "200일선 위면 매수, 아니면 매도"
            if self.tie_to_entry([action]) and self.reading.regime is not None:
                token = next(t for t in self.tokens if isinstance(t.value, RegimeFilterSpec))
                self.sell_with_market(token, action)
            return
        before = self.neighbour(self.index[id(action)], -1)
        if action.kind == "action" and before is not None and self.tokens[before].kind == "guard" and before in self.facts:
            self.claim(action)  # "손절 5%에 매도"

    def read_pause(self, group: _Group) -> None:
        """"200일선 아래면 사지 마" adds the opposite to the entry."""
        action = group.action
        assert action is not None
        if not group.conditions or not (self.reading.entry or self.open_strategy):
            return
        if any(j != "or" for j in group.joins[1:]):
            return
        regimes = [t for t in group.conditions if isinstance(t.value, RegimeFilterSpec)]
        own = [t for t in group.conditions if t not in regimes]
        flipped = [opposite(t.value) if isinstance(t.value, IndicatorConditionSpec) else None for t in own]
        found = [c for c in flipped if c is not None]
        if len(found) != len(own) or (own and self.reading.entry_logic == "any" and len(self.reading.entry) > 1):
            return
        if len(self.reading.entry) + len(found) > MAX_ENTRY_CONDITIONS:
            return
        for token in regimes:
            regime = token.value
            assert isinstance(regime, RegimeFilterSpec)
            if regime.on_fail != "exit_all":
                return
            pauses = regime.model_copy(update={"on_fail": "pause_buys"})
            if not self.claim(token, Fact("regime", pauses)):
                return
        self.add_entry(own, found)
        self.claim(action)

    def read_keep(self, group: _Group) -> None:
        """"팔지 말고 보유": there must be no rule that sells on a signal."""
        assert group.action is not None
        if not group.conditions and self.reading.entry:
            self.claim(group.action, Fact("signal_exit", None), Fact("exit_on_entry_false", False))

    def share_macd(self) -> None:
        """"MACD 골든크로스에 사고 데드크로스에 팔아" means the MACD both times, in either order."""
        def about_macd(condition: object) -> bool:
            return isinstance(condition, IndicatorConditionSpec) and condition.indicator == "macd_hist"

        def macd(operator: CompareOp) -> IndicatorConditionSpec:
            return IndicatorConditionSpec(
                kind="indicator_threshold", indicator="macd_hist", period=12, operator=operator, threshold=Decimal(0)
            )

        exit_when = self.reading.values.get("signal_exit")
        if not any(map(about_macd, self.reading.entry)) and not about_macd(exit_when):
            return
        for i, facts in list(self.facts.items()):
            token = self.tokens[i]
            if "크로스는" not in token.note_ko or not isinstance(token.value, IndicatorConditionSpec):
                continue
            same = macd("gt" if token.value.operator == "crosses_above" else "lt")
            if Fact("signal_exit", token.value) in facts:
                self.reading.values["signal_exit"] = same
                self.facts[i] = [Fact("signal_exit", same)]
            elif Fact("entry", token.value) in facts:
                self.reading.entry[:] = [same if c == token.value else c for c in self.reading.entry]
                self.facts[i] = [Fact("entry", same)]
            else:
                continue
            note = "앞뒤에서 MACD를 말해, 이 크로스도 MACD로 봤어요."
            self.tokens[i] = changed = replace(token, value=same, note_ko=note)
            self.index[id(changed)] = i
            self.entry_owners[:] = [changed if owner is token else owner for owner in self.entry_owners]

    def settle_logic(self) -> None:
        """Give a cross that names no lines those of the other cross, and state how entries join."""
        self.share_macd()
        golden = next((c for c in self.reading.entry if c.operator == "crosses_above"), None)
        exit_when = self.reading.values.get("signal_exit")
        if golden is not None and isinstance(exit_when, IndicatorConditionSpec) and exit_when.operator == "crosses_below":
            owner = next(i for i, facts in self.facts.items() if Fact("signal_exit", exit_when) in facts)
            if "크로스는" in self.tokens[owner].note_ko:
                same = golden.model_copy(update={"operator": "crosses_below"})
                self.reading.values["signal_exit"] = same
                self.facts[owner] = [Fact("signal_exit", same)]
                self.tokens[owner] = token = replace(self.tokens[owner], note_ko="")
                self.index[id(token)] = owner
        if len(self.reading.entry) > 1:
            fact = Fact("entry_logic", self.reading.entry_logic)
            for owner_token in self.entry_owners:
                self.facts[self.index[id(owner_token)]].append(fact)

    def settle_joints(self) -> None:
        """A connecting word is read when what it connects was read the way it says."""
        for i, token in enumerate(self.tokens):
            if token.kind in {"filler", "break"}:
                self.facts.setdefault(i, [])
            elif token.kind == "price":
                target = self.neighbour(i, 1)
                if target is not None and target in self.facts and self.is_about_price(self.tokens[target]):
                    self.facts.setdefault(i, [])
            elif token.kind in {"and", "or", "only", "else"}:
                sides = [self.neighbour(i, step, across=frozenset({"filler", "break", "only", "symbol"})) for step in (-1, 1)]
                needed = sides[1:] if token.kind in {"only", "else"} else sides
                if all(j is None or j in self.facts for j in needed):
                    self.facts.setdefault(i, [])

    @staticmethod
    def is_about_price(token: Token) -> bool:
        value = token.value
        if isinstance(value, IndicatorConditionSpec):
            return value.indicator not in {"rsi", "macd_hist", "volume_ratio", "traded_value", "traded_value_ratio"} and value.secondary_indicator is None
        return isinstance(value, PriceMove)

    def finish(self) -> SentenceReading:
        reading = self.reading
        for i, token in enumerate(self.tokens):
            is_entry = any(fact.slot == "entry" for fact in self.facts.get(i, []))
            if is_entry and isinstance(token.value, PriceMove) and token.value.period is None and not token.note_ko:
                token = replace(token, note_ko="며칠 고점인지 말하지 않아 20일 고점과 비교해요.")
            if i in self.facts:
                reading.phrases.append(Phrase(token, tuple(self.facts[i])))
            else:
                reading.unread.append(token)
        return reading


def read_sentence(
    text: str, named: list[Token] | None = None, *, us: bool = False, open_strategy: bool = False
) -> SentenceReading:
    """Read a whole sentence. `named` are the places where the traded stock is written."""
    text = plain_characters(text)
    return _Reader(text, split_words(text, named or []), us=us, open_strategy=open_strategy).read()
