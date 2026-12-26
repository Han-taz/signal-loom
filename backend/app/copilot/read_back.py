"""Compares a proposed strategy with the user's message, whatever the model said about it (P.1).

The graph and the message are read by rules, and every clause gets one of three answers: it is in
the graph, it is there differently, or the rules cannot tell. Only the first counts as done. A
change that no clause asked for gets a row of its own.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.copilot.change_set import NotUnderstood, keywords
from app.workflow.dna_parser import read_for_stock
from app.workflow.graph_reading import (
    GraphReading,
    UnreadableGraph,
    problems,
    read_graph,
    same_fact,
)
from app.workflow.models import ExecutionPolicy, WorkflowGraph
from app.workflow.prompt_reading import (
    OWN_SHARES_TEXT,
    assumptions_of,
    built_instead,
    describe_fact_en,
    describe_fact_ko,
    explain_unread,
    unread_phrases,
)
from app.workflow.sentence import Fact, Phrase, SentenceReading
from app.workflow.sentence_words import is_budget, plain_characters

CheckStatus = Literal["done", "differs", "not_checked", "not_asked"]


class RequestCheck(BaseModel):
    """One part of the message, or one unasked change, compared with the proposed strategy."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str
    status: CheckStatus
    asked: str = ""
    built: str = ""
    reason: str = ""


@dataclass(frozen=True)
class ReadBack:
    checks: list[RequestCheck]
    warnings: tuple[str, ...] = ()


def _read(graph: WorkflowGraph) -> GraphReading | None:
    try:
        return read_graph(graph)
    except UnreadableGraph:
        return None


def _say(facts: Iterable[Fact], *, ko: bool) -> str:
    return ", ".join(sorted({describe_fact_ko(f) if ko else describe_fact_en(f) for f in facts}))


def _instead(facts: Iterable[Fact], reading: GraphReading, *, ko: bool) -> str:
    found = []
    for fact in facts:
        if fact.slot in reading.overruled:
            found.append(
                "AI 검토가 이 규칙을 따르지 않을 수 있어요" if ko else "the AI review can overrule this rule"
            )
        else:
            found.append(built_instead(same_fact(fact), reading.facts, ko=ko))
    return ", ".join(dict.fromkeys(found))


def _unreadable(ko: bool) -> str:
    return (
        "주문이 여러 개인 전략이라 말씀하신 것과 비교하지 못했어요. 직접 확인해 주세요."
        if ko
        else "This strategy has several orders, so it could not be compared with your words. Check it."
    )


def _formulas(new: GraphReading | None, old: GraphReading | None = None, *, ko: bool) -> list[str]:
    """Formulas of a strategy that no sentence can state, without those it had before."""
    before = old.other_rules if old is not None else ()
    rules = new.other_rules if new is not None else ()
    return [r[0 if ko else 1] for r in rules if r[1].startswith("formula ") and r not in before]


def _not_comparable(phrase: str, formulas: Sequence[str], ko: bool) -> str:
    if formulas:
        # Something was built that may be this very part, so it cannot be called missing.
        return (
            f"수식으로 만든 부분이라 비교하지 못했어요. 이 뜻이 맞는지 확인해 주세요: {', '.join(formulas)}"
            if ko
            else f"This part may be the formula, which could not be compared. Check it: {', '.join(formulas)}"
        )
    if is_budget(phrase):
        return (
            "금액으로 크기를 정하는 설정은 없어요. 자산의 몇 %인지 확인해 주세요."
            if ko
            else "There is no size in money. Check the share of equity."
        )
    known = explain_unread(phrase)
    if known is not None:
        return known[0 if ko else 1]
    return (
        "이 말을 전략과 비교하지 못했어요. 들어갔는지 직접 확인해 주세요."
        if ko
        else "This could not be compared with the strategy. Check it yourself."
    )


def _check_phrases(
    text: str, reading: SentenceReading, built: GraphReading | None, *, ko: bool, trusted: bool = False,
    formulas: Sequence[str] = (),
) -> list[tuple[RequestCheck, tuple[Fact, ...]]]:
    """Judge each phrase of a sentence. Phrases without a setting of their own are left out."""
    found: list[tuple[int, RequestCheck, tuple[Fact, ...]]] = []
    for phrase in reading.phrases:
        if not phrase.facts:
            continue
        words = text[phrase.token.start : phrase.token.end].strip(" ,.")
        asked = _say(phrase.facts, ko=ko)
        if built is None:
            check = RequestCheck(text=words, status="not_checked", asked=asked, reason=_unreadable(ko))
        else:
            wrong = [f for f in phrase.facts if not built.holds(f, even_if_overruled=trusted)]
            if not wrong:
                check = RequestCheck(text=words, status="done", asked=asked)
            elif all(f.slot in built.unclear for f in wrong):
                others = ", ".join(rule[0 if ko else 1] for rule in built.other_rules)
                check = RequestCheck(
                    text=words, status="not_checked", asked=asked, built=others,
                    reason=f"조건이 이렇게 묶여 있어 비교하지 못했어요: {others}"
                    if ko
                    else f"The conditions are combined in a way that could not be compared: {others}",
                )  # fmt: skip
            else:
                check = RequestCheck(
                    text=words, status="differs", asked=_say(wrong, ko=ko),
                    built=_instead(wrong, built, ko=ko),
                )  # fmt: skip
        found.append((phrase.token.start, check, phrase.facts))
    unread = list(reading.unread)
    if any(t.kind != "action" for t in unread):
        # "많이 빠졌을 때 사고": the condition is what could not be read, not the wish to buy.
        unread = [t for t in unread if not (t.kind == "action" and t.value == "buy")]
    at = 0
    for words in unread_phrases(text, unread):
        start = text.find(words, at)
        at = start + len(words)
        if keywords(words):
            reason = _not_comparable(words, formulas, ko)
            found.append((start, RequestCheck(text=words, status="not_checked", reason=reason), ()))
    return [(check, facts) for _, check, facts in sorted(found, key=lambda item: item[0])]


# -- new strategies ----------------------------------------------------------------------------


def check_new(message: str, graph: WorkflowGraph, *, ko: bool) -> ReadBack:
    """Compare a new strategy with the sentence that asked for it."""
    built = _read(graph)
    text = plain_characters(message)
    if built is None:
        reason = _unreadable(ko)
        return ReadBack([RequestCheck(text=text.strip()[:300], status="not_checked", reason=reason)])
    reading = read_for_stock(text, built.symbol)
    checks = [check for check, _ in _check_phrases(text, reading, built, ko=ko, formulas=_formulas(built, ko=ko))]
    kept = [p for p in reading.phrases if all(built.holds(f) for f in p.facts)]
    checks += [
        RequestCheck(text=line, status="not_asked") for line in _unasked_settings(kept, built, graph, ko=ko)
    ]
    return ReadBack(checks, warnings=tuple(p[0 if ko else 1] for p in problems(built)))


def _unasked_settings(
    phrases: Sequence[Phrase], built: GraphReading, graph: WorkflowGraph, *, ko: bool
) -> list[str]:
    said = {same_fact(f) for p in phrases for f in p.facts}
    if ko:
        lines = [a.text_ko.removeprefix("말하지 않은 설정이에요: ") for a in assumptions_of(phrases, built.facts)]
    else:
        lines = sorted(
            describe_fact_en(f)
            for f in built.facts
            if f.value is not None and f.value is not False and same_fact(f) not in said
        )
    lines += [rule[0 if ko else 1] for rule in built.other_rules]
    if graph.execution_policy is ExecutionPolicy.DRY_RUN:
        lines.append("신호만 보내고 주문은 내지 않아요." if ko else "It only sends signals and places no order.")
    lines.append(OWN_SHARES_TEXT[built.settings["own_shares_only"] == "yes"][0 if ko else 1])
    offset = built.settings.get("limit_offset_bps", "0")
    if offset != "0" and Fact("order_kind", "limit") in built.facts:
        lines.append(f"지정가를 현재가에서 {offset}bp 옮겨요." if ko else f"The limit price moves by {offset} bp.")
    return lines


def unmet(checks: Iterable[RequestCheck], *, ko: bool) -> list[NotUnderstood]:
    """The entries of `not_understood`: every part that differs or could not be compared."""
    found: list[NotUnderstood] = []
    for check in checks:
        if check.status == "differs":
            told = (
                f"요청: {check.asked}. 만든 전략: {check.built}."
                if ko
                else f"You asked for: {check.asked}. The strategy has: {check.built}."
            )
            found.append(NotUnderstood(text=check.text, reason=f"{told} {check.reason}".strip()))
        elif check.status == "not_checked":
            found.append(NotUnderstood(text=check.text, reason=check.reason))
    return found
