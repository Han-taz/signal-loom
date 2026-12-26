"""Turns one edit into cards that each do exactly what they say (P.1).

Only the app's own reader makes a card, from a clause that it read completely, and the finished graph
is read back before it is offered. A clause that it cannot read changes nothing: the answer names it,
gives the reason, and offers sentences that were followed once before they are shown.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

from app.copilot.asked_for import (
    asks_for_more_room,
    asks_for_something,
    asks_to_remove,
    names_a_sale,
    rules_that_stay,
    topics_of,
    weakens_protection,
)
from app.copilot.change_set import EditStep, apply_steps
from app.copilot.changes import (
    LIST_SLOTS,
    Change,
    changes_between,
    plain_facts,
    read_or_none,
    selling_rules,
    sells_at_all,
)
from app.copilot.everyday import CannotDo, in_plain_words
from app.copilot.rule_edits import ClauseReading, read_edit_clauses
from app.copilot.signal_edits import ALREADY
from app.domain.errors import WorkflowValidationError
from app.workflow.dna_parser import with_rsi_named
from app.workflow.graph_reading import problems, why_it_never_buys
from app.workflow.models import WorkflowGraph
from app.workflow.patch_ops import WorkflowPatchOp, apply_workflow_patch
from app.workflow.prompt_reading import explain_unread, names_missing_data
from app.workflow.sentence_words import plain_characters
from app.workflow.spoken import in_plain_spelling
from app.workflow.strategy_spec import IndicatorConditionSpec


@dataclass(frozen=True)
class NotOffered:
    """A part of the message without a card: why, and sentences that work."""

    text: str
    reason: str
    answers: tuple[str, ...] = ()
    # The reader does not know what these words mean. A model may say them in other words.
    unread: bool = False
    # The strategy does this already, so nothing is missing.
    already: bool = False


@dataclass(frozen=True)
class Settlement:
    steps: list[EditStep]
    # Everything together.
    graph: WorkflowGraph
    refused: list[NotOffered]
    warnings: tuple[str, ...] = ()


def _apply(graph: WorkflowGraph, operations: Sequence[WorkflowPatchOp]) -> WorkflowGraph:
    return apply_workflow_patch(graph, list(operations)).candidate if operations else graph


_CROSS = re.compile(r"골든\s*크로스|데드\s*크로스|(?:golden|dead)\s*cross", re.IGNORECASE)
_NAMES_LINES = re.compile(r"macd|\d+\s*일?\s*(?:이동)?\s*(?:평균)?\s*선|\b(?:sma|ema)\b", re.IGNORECASE)


def _name_the_lines(text: str, base: WorkflowGraph) -> str:
    """"데드크로스에 팔아" in a strategy on the MACD, or on two averages, is about those."""
    if _CROSS.search(text) is None or _NAMES_LINES.search(text) is not None:
        return text
    reading = read_or_none(base)
    conditions = [f.value for f in plain_facts(reading) if f.slot in {"entry", "signal_exit"}] if reading is not None else []
    lines = {
        "MACD" if c.indicator == "macd_hist" else f"{c.period}일선 {c.secondary_period}일선"
        for c in conditions
        if isinstance(c, IndicatorConditionSpec) and (c.indicator == "macd_hist" or c.kind == "indicator_cross")
    }
    return _CROSS.sub(lambda cross: f"{lines.copy().pop()} {cross.group()}", text) if len(lines) == 1 else text


class EditRequest:
    """One message about one strategy, as the reader understands it."""

    def __init__(self, message: str, base: WorkflowGraph, selected_node_id: str | None = None, *, ko: bool = True) -> None:
        self.base, self.ko = base, ko
        self.steps: list[EditStep] = []
        self.refused: list[NotOffered] = []
        self._read(message, selected_node_id)
        if (ko or re.search(r"[가-힣]", message) is not None) and any(r.unread for r in self.refused):
            self._read_in_everyday_words(message)

    def _read_in_everyday_words(self, message: str) -> None:
        """What the reader could not follow, through the glossary. Used whole or not at all."""
        unknown: list[str] = []
        said = in_plain_words(message, self.base, on_unknown=unknown.append)
        if isinstance(said, CannotDo):
            reason = NotOffered(message.strip(), self._say(said.ko, said.en), said.answers)
            # What the reader did follow stays offered. The reason stands for the rest.
            self.refused = [*(r for r in self.refused if not r.unread), reason]
            return
        if said is None:
            word = next((w for w in unknown if re.fullmatch(r"[가-힣]{2,}", w)), None)
            if word is not None:
                self.refused = [
                    replace(r, reason=self._say(f"'{word}'라는 말을 아직 몰라요. 앱이 아는 말은 용어사전에 있어요.", f"The app does not know the word {word!r}."))
                    if r.unread and r.reason == self._say(*_NOT_READ) and word in r.text else r
                    for r in self.refused
                ]  # fmt: skip
            return
        if not said.sentence:
            listed = " / ".join(selling_rules(self.base, ko=True) or ["없음"])
            kept = f"그대로 두라는 말로 읽어서 아무것도 바꾸지 않았어요. 지금 파는 규칙: {listed}."
            self.steps = []
            self.refused = [NotOffered(message.strip(), self._say(kept, "Read as a wish to keep the rules, so nothing changes."), already=True)]
            return
        again = EditRequest.__new__(EditRequest)
        again.base, again.ko, again.steps, again.refused = self.base, self.ko, [], []
        again._read(said.sentence, None)
        left = selling_rules(apply_steps(self.base, again.steps), ko=True) or []
        if again.is_followed and set(said.stays) <= set(left):
            self.steps = again.steps
            passed = self._say("규칙과 상관없는 설명으로 보고 넘어갔어요.", "Taken as a remark, not as a rule.")
            self.refused = [NotOffered(remark, passed, already=True) for remark in said.remarks]

    def _read(self, message: str, selected_node_id: str | None) -> None:
        base, ko = self.base, self.ko
        graph = base
        words = _name_the_lines(in_plain_spelling(plain_characters(message)), base)
        clauses = _clauses(words, base, selected_node_id)
        for clause in clauses:
            if clause.refusal is not None:
                if asks_for_something(clause.text) or clause.refusal.answers:
                    self.refused.append(self._not_offered(clause))
                continue
            step = EditStep(clause.text, clause.operations, rebuild=clause.redo)
            after = _apply(graph, step.on(graph))
            found = changes_between(graph, after, ko=ko)
            if not found:
                self.refused.append(NotOffered(clause.text, self._say(*ALREADY), already=True))
                continue
            if (side_effect := self._unasked_loss(clause.text, found)) is not None:
                self.refused.append(side_effect)
                continue
            self.steps.append(step)
            graph = after
        if not (self.steps or self.refused):
            self.refused = [NotOffered(message.strip(), self._say(*_NOT_READ), unread=True)]
        self._drop_contradictions()
        self._drop_what_the_market_does()
        self._keep_the_sales_while_unread()
        self._name_the_other_sales()

    def _say(self, ko: str, en: str) -> str:
        return ko if self.ko else en

    @property
    def is_followed(self) -> bool:
        """True when every word was read, and something changes."""
        return bool(self.steps) and all(r.already for r in self.refused)

    @property
    def unread(self) -> list[str]:
        return [r.text for r in self.refused if r.unread]

    def _not_offered(self, clause: ClauseReading) -> NotOffered:
        refusal = clause.refusal
        assert refusal is not None
        if refusal.reason_ko == ALREADY[0] and not asks_to_remove(clause.text):
            return NotOffered(clause.text, self._say(*ALREADY), already=True)
        if clause.impossible is not None or refusal.answers:
            return NotOffered(clause.text, self._say(refusal.reason_ko, refusal.reason_en), refusal.answers)
        if names_missing_data(clause.text) and (why := explain_unread(clause.text)) is not None:
            return NotOffered(clause.text, self._say(*why))
        if (named := with_rsi_named(clause.text)) is not None:
            return NotOffered(clause.text, self._say(*(explain_unread(clause.text) or _NOT_READ)), (named,))
        # The reader's own reason says more than a guess about the words, except when it only says "not read".
        # A rule that should go and is still there is never "already so".
        says_little = refusal.reason_ko.startswith((_NOT_READ[0], ALREADY[0], "이해하지 못한 표현"))
        known = explain_unread(clause.text) if says_little else None
        reason = known if known is not None else _NOT_READ if refusal.reason_ko == ALREADY[0] else (refusal.reason_ko, refusal.reason_en)
        return NotOffered(clause.text, self._say(*reason), unread=True)

    def _unasked_loss(self, text: str, found: Iterable[Change]) -> NotOffered | None:
        """Refuse a request that also takes away a sale or a stop that it does not name."""
        topics = topics_of(text)
        stays = rules_that_stay(text)
        if any(c.slot in stays and weakens_protection(c) for c in found):
            return NotOffered(text, self._say(*_NOT_READ), unread=True)
        if _ONLY_THAT.search(text):
            return None  # "익절 20%만 남겨" names what stays.
        for change in found:
            if not weakens_protection(change) or change.after is not None:
                continue
            if change.slot in topics or (change.slot in LIST_SLOTS and "signal_exit" in topics):
                continue
            return NotOffered(
                text,
                self._say(
                    f"이렇게 하면 '{change.old_text}' 규칙도 없어져요. 말하지 않은 파는 규칙은 지우지 않아요.",
                    f"This would also remove the rule {change.old_text!r}, which you did not mention.",
                ),
            )
        return None

    def _keep_the_sales_while_unread(self) -> None:
        """"손절은 없애고 -6퍼 되면 ..." with a part that nobody read: the stop stays until the rest is clear."""
        if not self.unread:
            return
        kept: list[EditStep] = []
        for step in self.steps:
            lost = [c for c in changes_between(self.base, _apply(self.base, step.on(self.base)), ko=self.ko) if weakens_protection(c) and c.after is None]
            if not lost:
                kept.append(step)
                continue
            reason = self._say(
                "다른 부분을 이해하지 못해서, 파는 규칙을 없애는 이 변경도 멈췄어요. 이 말만 따로 보내면 돼요.",
                "Another part was not understood, so this change, which takes a selling rule away, waits too. Send it alone.",
            )
            self.refused.append(NotOffered(step.request, reason))
        self.steps = kept

    def _drop_what_the_market_does(self) -> None:
        """"S&P500이 200일선 아래면 다 팔고 사지도 마": a market filter stops buying, so the second half is done."""
        reading = read_or_none(apply_steps(self.base, self.steps))
        if reading is not None and any(f.slot == "regime" for f in plain_facts(reading)):
            self.refused = [r for r in self.refused if _BUYS_NOTHING.fullmatch(r.text.strip()) is None]

    def _name_the_other_sales(self) -> None:
        """"데드크로스에만 팔아" is not done already while a stop sells, too."""
        sales = selling_rules(apply_steps(self.base, self.steps), ko=self.ko) or []
        if len(sales) < 2:
            return
        listed = " / ".join(sales)
        reading = read_or_none(self.base)
        guards = {f.slot for f in plain_facts(reading)} if reading is not None else set()
        drops = [f"{word}만 없애줘" for slot, word in _GUARD_WORDS if slot in guards]
        for index, refusal in enumerate(self.refused):
            if not refusal.already or not names_a_sale(refusal.text):
                continue
            if _ONLY_SALE.search(refusal.text) is None:
                reason = self._say(f"{ALREADY[0]} 지금 파는 규칙은 {len(sales)}개예요: {listed}.", f"{ALREADY[1]} It sells on: {listed}.")
                self.refused[index] = replace(refusal, reason=reason)
                continue
            reason = self._say(
                f"그 규칙은 이미 있지만 이 전략은 다른 규칙으로도 팔아요: {listed}. 어느 것을 없앨지 골라 주세요.",
                f"That rule is there, but the strategy also sells on others: {listed}. Choose what goes.",
            )
            self.refused[index] = NotOffered(refusal.text, reason, tuple(dict.fromkeys((", ".join(drops), *drops))) if drops else ())

    def _drop_contradictions(self) -> None:
        """Two values for one setting, and rules that can never buy, get a reason instead of a card."""
        values: dict[str, tuple[int, Change]] = {}
        clash: dict[int, str] = {}
        graph = self.base
        for index, step in enumerate(self.steps):
            after = _apply(graph, step.on(graph))
            for change in changes_between(graph, after, ko=self.ko):
                if change.slot in LIST_SLOTS or change.derived:
                    continue
                if change.slot in values and values[change.slot][1].after != change.after:
                    other, first = values[change.slot]
                    both = f"{first.new_text or '-'} / {change.new_text or '-'}"
                    clash[other] = clash[index] = self._say(
                        f"같은 설정에 두 값을 말했어요: {both}. 하나만 골라 주세요.",
                        f"One setting got two values: {both}. Choose one.",
                    )
                values[change.slot] = (index, change)
            graph = after
        for index, step in enumerate(self.steps):
            # "파는 조건 다 빼줘" is one request with a card for each rule, and stands or falls as a whole.
            if index not in clash and (same := next((i for i in clash if self.steps[i].request == step.request), None)) is not None:
                clash[index] = clash[same]
        asked = {i: self.steps[i].request for i in clash}
        self.refused += [NotOffered(text, clash[next(i for i in sorted(clash) if asked[i] == text)], tuple(dict.fromkeys(asked.values()))) for text in dict.fromkeys(asked[i] for i in sorted(clash))]
        self.steps = [s for i, s in enumerate(self.steps) if i not in clash]
        self.steps, refused = self._that_can_trade(self.steps)
        self.refused += refused

    def _that_can_trade(self, steps: Sequence[EditStep]) -> tuple[list[EditStep], list[NotOffered]]:
        """Leave out the steps after which the strategy could never buy again."""
        if why_it_never_buys(self.base) is not None:
            return list(steps), []
        kept: list[EditStep] = []
        refused: list[NotOffered] = []
        graph = self.base
        for step in steps:
            after = _apply(graph, step.on(graph))
            if (reason := why_it_never_buys(after)) is None:
                kept.append(step)
                graph = after
                continue
            partners = self._conflicting(kept, step)
            for other in [*partners, step]:
                refused.append(NotOffered(other.request, reason[0 if self.ko else 1], self._instead(step)))
            kept = [s for s in kept if s not in partners]
            graph = apply_steps(self.base, kept)
        return kept, refused

    def _conflicting(self, kept: Sequence[EditStep], step: EditStep) -> list[EditStep]:
        """The requests of this message that contradict `step`; none when the strategy itself does."""
        try:
            if why_it_never_buys(_apply(self.base, step.on(self.base))) is not None:
                return []
        except WorkflowValidationError:
            return []
        for other in kept:
            pair = apply_steps(self.base, [other, step])
            if why_it_never_buys(pair) is not None:
                return [other]
        return list(kept)

    def _instead(self, step: EditStep) -> tuple[str, ...]:
        """The same condition in the place of the one that it contradicts."""
        after = _apply(self.base, step.on(self.base))
        for change in changes_between(self.base, after, ko=True):
            if change.slot in {"entry", "signal_exit"} and isinstance(change.after, IndicatorConditionSpec):
                side = "사는" if change.slot == "entry" else "파는"
                return (f"{side} 조건을 {change.new_text}로 바꿔줘",)
        return ()

    # -- sentences that work --------------------------------------------------------------------------

    def works(self, sentence: str) -> bool:
        """Follow the sentence once: every word is read, and it changes the strategy."""
        try:
            return EditRequest(sentence, self.base, ko=self.ko).is_followed
        except WorkflowValidationError:
            return False

    def _tried(self, sentence: str) -> str:
        """The sentence when it works. One that the strategy does already gets another number."""
        for text in (sentence, sentence.replace("20%", "10%"), sentence.replace("30 이하", "25 이하")):
            if self.works(text):
                return text
        return ""

    def settle(self) -> Settlement:
        """The cards, and for the rest the reasons with answers that were tried."""
        graph = apply_steps(self.base, self.steps)
        old, new = read_or_none(self.base), read_or_none(graph)
        known = problems(old) if old is not None else []
        warnings = [p[0 if self.ko else 1] for p in (problems(new) if new is not None else []) if p not in known]
        if sells_at_all(self.base) and not sells_at_all(graph):
            warnings.append(
                self._say(
                    "모두 적용하면 파는 규칙이 하나도 없어요. 산 주식은 직접 팔 때까지 그대로 있어요.",
                    "With all of this no rule sells any more. Shares stay until you sell them yourself.",
                )
            )
        warnings += self._lost_wait(graph)
        refused = [replace(r, answers=tuple(dict.fromkeys(t for a in r.answers if (t := self._tried(a))))) for r in self.refused]
        return Settlement(self.steps, graph, refused, tuple(warnings))

    def _lost_wait(self, graph: WorkflowGraph) -> list[str]:
        """The wait before buying again lives with the stops. It goes with the last of them, and no single card says so."""

        def waits(after: WorkflowGraph) -> list[str]:
            return [c.old_text for c in changes_between(self.base, after, ko=self.ko) if c.slot == "reentry_cooldown_bars" and c.after is None]

        lost = waits(graph)
        if not lost or any(waits(_apply(self.base, s.on(self.base))) for s in self.steps):
            return []
        return [self._say(f"모두 적용하면 이 규칙도 없어져요: {lost[0]}.", f"With all of this one more rule goes: {lost[0]}.")]

    def ideas(self) -> tuple[str, ...]:
        """Sentences on the topics of the unread clauses, made from the strategy's own numbers."""
        reading = read_or_none(self.base)
        if reading is None:
            return ()
        value = {f.slot: f.value for f in plain_facts(reading) if f.slot not in LIST_SLOTS}
        conditions = {
            slot: [f.value for f in plain_facts(reading) if f.slot == slot and isinstance(f.value, IndicatorConditionSpec)]
            for slot in ("entry", "signal_exit")
        }
        topics = frozenset().union(*(topics_of(text) for text in self.unread))
        vague = not topics
        found: list[str] = []
        if (vague or "signal_exit" in topics) and conditions["signal_exit"]:
            line = conditions["signal_exit"][0]
            if line.indicator in {"sma", "ema"} and line.secondary_period is None:
                found.append(f"{line.period}일선을 {line.period * 2}일선으로 바꿔줘")
            elif line.indicator == "rsi" and line.threshold is not None and line.threshold <= 85:
                found.append(f"RSI {line.threshold + 10:f} 넘으면 팔게 해줘")
        if vague or "entry" in topics:
            levels = [c for c in conditions["entry"] if c.indicator == "rsi" and c.threshold is not None and 15 <= c.threshold <= 50]
            found += [f"RSI {c.threshold - 5:f} 이하면 사게 해줘" for c in levels if c.threshold is not None][:1]
            found.append("코스피200이 200일선 위일 때만 사게 해줘")
        if vague or ("stop_loss_pct" in topics and "signal_exit" not in topics):
            stop = value.get("stop_loss_pct")
            wider = any(map(asks_for_more_room, self.unread))
            level = None if stop is None else (stop * (150 if wider else 60)).normalize()
            found.append("손절 7% 추가해줘" if level is None else f"손절 {level:f}%로 바꿔줘")
        size = value.get("equity_fraction")
        if size is not None and (vague or "equity_fraction" in topics):
            found.append(f"비중을 {(size * 50).normalize():f}%로 바꿔줘")
        return tuple(idea for idea in dict.fromkeys(found) if self.works(idea))[:3]


_GUARD_WORDS = (("stop_loss_pct", "손절"), ("take_profit_pct", "익절"), ("trailing_stop_pct", "추적 손절"))
# "...에만 팔아", "손절은 하지 말고 ... 팔아": nothing else may sell.
_ONLY_SALE = re.compile(r"만\s*(?:[^\s,]+\s+){0,2}(?:팔|파는|매도|정리|청산)|(?:하지\s*)?말고|빼고|\bonly\b|\binstead\b", re.IGNORECASE)
_BUYS_NOTHING = re.compile(r"(?:새로\s*|더\s*)?(?:사지|매수하지)(?:도|는)?\s*(?:마|말)\S*(?:\s*(?:줘|주세요))?")
_ONLY_THAT = re.compile(r"만\s*(?:남|두고|둬|있으면)")
_NOT_READ = ("이 말을 앱의 규칙으로 읽지 못했어요.", "The app could not read this as a rule.")


def _clauses(message: str, base: WorkflowGraph, selected: str | None) -> list[ClauseReading]:
    found = read_edit_clauses(base, message, selected)
    if any(c.refusal is not None for c in found) and base.name in message:
        # "삼성 추세 비중 20%로 바꿔줘" starts with the name of the strategy.
        without = read_edit_clauses(base, message.replace(base.name, " ", 1), selected)
        if sum(c.refusal is not None for c in without) < sum(c.refusal is not None for c in found):
            return without
    return found
