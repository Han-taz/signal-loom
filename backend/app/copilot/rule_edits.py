"""Reads Korean/English edits of one strategy, clause by clause.

A clause counts only when every word of it is understood. Each change it asks for is a
`ClauseReading` of its own, which can be built again on another version of the graph, so that any
selection of changes does exactly what its clauses say.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from functools import partial
from typing import Literal

from app.copilot.change_set import keywords
from app.copilot.signal_edits import (
    ALREADY,
    Refused,
    both_sides,
    change_signals,
    contradiction,
    exchange_both,
    move_line,
    say,
    signal_operations,
    swap_wish,
    wish_of,
)
from app.copilot.signal_rewrite import Signals, enough_bars, signals_of
from app.domain.errors import WorkflowValidationError
from app.domain.models import Symbol
from app.workflow.condition_words import read_condition, with_josa
from app.workflow.dna_parser import read_about, stock_named_alone, without_own_name
from app.workflow.graph_reading import UnreadableGraph, read_graph
from app.workflow.models import ExecutionPolicy, WorkflowGraph, WorkflowNodeSpec
from app.workflow.patch_ops import (
    AddNodeOp,
    RemoveNodeOp,
    RenameWorkflowOp,
    SetPolicyOp,
    UpdateNodeConfigOp,
    WorkflowPatchOp,
    apply_workflow_patch,
)
from app.workflow.prompt_reading import (
    Impossible,
    PromptUnderstanding,
    explain_unread,
    unread_phrases,
    why_impossible,
)
from app.workflow.sentence import Fact, opposite, same_condition
from app.workflow.sentence_words import Token, benchmark_of, is_budget, plain_characters
from app.workflow.strategy_spec import IndicatorConditionSpec

Verb = Literal["add", "remove", "set"]


@dataclass(frozen=True)
class RuleRefusal:
    """A clause that could not be followed, and why. `others` holds the rest of them."""

    clause: str
    reason_ko: str
    reason_en: str
    others: tuple[RuleRefusal, ...] = ()
    # Sentences that would work. With them the refusal is a question or a proposal of its own.
    answers: tuple[str, ...] = ()


_POLITE = r"(?:\s*(?:해|하고|하))?(?:\s*(?:줘요|줘|죠|주세요|주고|주라|주면|주시면|줄래|요))?"
_UP = r"(?:올려|올리고|높여|높이고|늘려|늘리고)"
_DOWN = r"(?:낮춰|낮추고|내려|내리고|줄여|줄이고)"
_VERBS: tuple[tuple[Verb, re.Pattern[str]], ...] = (
    (
        "add",
        re.compile(
            rf"(?:추가|삽입|붙여|붙이고|넣어|넣고|달아|달고|걸어|걸고){_POLITE}|\b(?:add|insert|attach|include|put)\b"
        ),
    ),
    (
        "remove",
        re.compile(
            rf"(?:삭제|제거|빼고|빼|지워|지우고|없애고|없애|떼고|떼){_POLITE}|(?:이|가|은|는)?\s*필요\s*없\S*|\b(?:delete|remove|drop)\b"
        ),
    ),
    (
        "set",
        re.compile(
            rf"(?:바꿔|바꾸고|변경|수정|설정|조정|맞춰|맞추고|적용){_POLITE}(?:\s*(?:하고\s*)?싶어요?)?"
            r"|(?<=로)\s*(?:하고(?!\s*싶)|해\s*(?:줘요?|주세요)|하자|해)(?![가-힣])"
            # "익절 15%로 올려줘" states the new value; "비중 5% 줄여줘" states a difference.
            rf"|(?:(?<=로)|(?<=로\s)|(?<=까지)|(?<=까지\s))(?:{_UP}|{_DOWN}){_POLITE}|\b(?:set|change|update|adjust|make)\b"
        ),
    ),
)
_CLAUSE_BREAK = re.compile(
    r"\s*(?:[;\n]|,(?!\d{3}(?!\d)))\s*(?:and\s+|그리고\s+)?|\.\s+|\s+(?:and\s+then|and|then|그리고|및)\s+"
    r"|(?<=추가하고)\s+(?!싶)|(?<=삭제하고)\s+(?!싶)|(?<=제거하고)\s+(?!싶)|(?<=변경하고)\s+(?!싶)|(?<=수정하고)\s+(?!싶)"
    r"|(?<=설정하고)\s+(?!싶)|(?<=조정하고)\s+(?!싶)|(?<=붙이고)\s+(?!싶)|(?<=넣고)\s+(?!싶)|(?<=달고)\s+(?!싶)|(?<=걸고)\s+(?!싶)"
    r"|(?<=빼고)\s+(?!싶)|(?<=지우고)\s+(?!싶)|(?<=없애고)\s+(?!싶)|(?<=떼고)\s+(?!싶)|(?<=바꾸고)\s+(?!싶)|(?<=맞추고)\s+(?!싶)"
    r"|(?<=로 하고)\s+(?!싶)|(?<=%하고)\s+|(?<=손절하고)\s+(?!싶)|(?<=익절하고)\s+(?!싶)"
    r"|(?<=주고)\s+(?!싶)|(?<=팔고)\s+(?!싶)|(?<=게 하고)\s+(?!싶)|(?<=올리고)\s+(?!싶)|(?<=높이고)\s+(?!싶)|(?<=늘리고)\s+(?!싶)|(?<=낮추고)\s+(?!싶)|(?<=내리고)\s+(?!싶)|(?<=줄이고)\s+(?!싶)"
    r"|(?<=[꿔춰해어빼애워]줘)\s+(?=\S{2})|(?<=[늘올내달]려줘)\s+(?=\S{2})|(?<=주세요)\s+(?=\S{2})|(?<=말고 알림만 줘)\s+"
    r"|(?<=그대로 두고)\s+|(?<=싶은데)\s+(?:대신(?:에)?\s+)?|(?<=[^초])(?:과|와|랑)\s+",
    re.IGNORECASE,
)
_QUOTED = re.compile(r"[\"“][^\"”]+[\"”]|「[^」]+」|(?<!\w)'[^']+'(?![a-zA-Z0-9])")
# "첫째, ... 둘째, ..." and "1. ... 2. ..." number the requests and say nothing themselves.
_LIST_WORDS = re.compile(
    r"(?:(?<=^)|(?<=[\s,.;]))(?:"
    r"(?:첫|두|둘|세|셋|네|넷|다섯)\s*(?:번)?째(?:로|는)?(?![가-힣])|첫\s*번째(?:로|는)?|마지막으로|다음으로|우선|먼저|일단|[①②③④⑤]"
    r"|\d{1,2}[.)](?=\s)|\b(?:first(?:ly)?|second(?:ly)?|third(?:ly)?|finally|lastly)\b"
    r")\s*[,:]?\s*",
    re.IGNORECASE,
)
_FILLER = frozenset(
    [
        "아", "음", "어", "자", "야", "근데", "그럼", "그러면", "이제", "걍", "진짜", "바로", "걸로", "거로", "가자", "해줄래", "줄래", "해주라", "방금", "아까", "거", "것", "그거", "이거", "말한", "중에", "중에서", "제안", "만", "딱", "그냥", "좀더", "제발", "따로", "정도", "정도로", "주문", "무조건", "아예", "그냥", "계속", "일단", "우선", "싶어", "싶어요", "싶은데", "싶은데요", "좋겠어", "좋겠어요",
        "하면", "해", "해줘", "해주세요", "해줘요", "하고", "하자", "부탁", "부탁해", "부탁해요", "부탁드려요", "줘", "주세요", "한", "번에", "더",
        "여기에", "여기", "여기서", "이", "그", "현재", "지금", "전략", "워크플로우", "노드", "블록", "조건", "가드",
        "필터", "지표", "규칙", "기준", "좀", "하나", "the", "a", "an", "to", "of", "in", "on",
        "for", "from", "it", "its", "my", "this", "that", "please", "node", "filter",
        "guard", "condition", "rule", "strategy", "workflow", "indicator",
    ]
)
# "손절과 익절 모두": every rule that was named.
_EVERY = re.compile(r"(?<![가-힣])(?:둘\s*다|모두|전부|모든|전체|다|싹|하나도)(?![가-힣])")
_PARTICLE = re.compile(r"(?:으로|까지|에서|을|를|은|는|이|가|에|의|도|로)$")

_UNIT = r"(?:%|퍼센트|퍼(?![가-힣])|퍼(?=로)|프로(?!그램)|푸로|percent)"
# "손절 7" without a unit is a percentage, unless another unit or digit follows.
_UNIT_OR_NONE = rf"(?:{_UNIT}|(?![\d.]|\s*(?:원|만|천|억|달러|주|일|봉|배|번|개|회|이상|이하|~|-)))"
_PCT = rf"[-+]?(\d+(?:\.\d+)?)\s*{_UNIT}"
_JOIN = r"(?:을|를|은|는|도)?\s*(?:to|at|of|=|:)?\s*"
_GUARDS: tuple[tuple[str, str], ...] = (
    ("trailing_stop_pct", r"(?:트레일링(?:\s*스[탑톱])?|추적\s*손절|trailing[\s_-]*stop(?:[\s_-]*loss)?)"),
    ("take_profit_pct", r"(?:익절(?:선|가)?|take[\s_-]*profit)"),
    ("stop_loss_pct", r"(?:손절(?:선|가)?|스[탑톱]\s*로스|stop[\s_-]*loss|stop)"),
)
_LEVEL = rf"[-+]?(?P<{{}}>\d+(?:\.\d+)?)\s*{_UNIT}"
_LEVEL_AFTER_LABEL = rf"[-+]?(?P<level>\d+(?:\.\d+)?)\s*{_UNIT_OR_NONE}"
_GUARD_LEVEL = re.compile(
    rf"(?:{'|'.join(f'(?P<{key}>{label})' for key, label in _GUARDS)}){_JOIN}{_LEVEL_AFTER_LABEL}"
    rf"|{_LEVEL.format('level_before')}\s*(?:짜리\s*|에서\s*|에\s*)?"
    rf"(?:{'|'.join(f'(?P<{key}_after>{label})' for key, label in _GUARDS)})"
)
_ORDER_KIND = re.compile(r"(?:(?P<limit>지정가|limit(?:\s*orders?)?)|시장가|market\s*orders?)(?:\s*주문)?(?:으로|로)?(?![가-힣])")
_HALF_OR_DOUBLE = re.compile(
    r"(?:(?:투자\s*)?비중|추적\s*손절|트레일링|손절|익절)(?:을|를|은)?\s*(?:지금(?:의|보다)?\s*)?(?:(?P<half>절반|반)|(?P<double>두\s*배|2\s*배))(?:으로|로|만)?"
)
_SIZE_BY = re.compile(rf"(?:투자\s*)?비중(?:을|를|은)?\s*(?P<by>\d+(?:\.\d+)?)\s*(?:%|퍼센트|프로)\s*(?:p|포인트)?\s*(?:만큼\s*|더\s*|만\s*)*(?:{_UP}|{_DOWN})")
_LINE_WORD = r"(?:선|이평선?|이동\s*평균선?|평균선?)"
_LINE_SWAP = re.compile(
    rf"(?P<old>\d{{1,3}})\s*일\s*{_LINE_WORD}?\s*(?:을|를|에서|대신(?:에)?|말고)\s*(?P<new>\d{{1,3}})\s*일\s*{_LINE_WORD}?(?:으로|로)?(?![가-힣])"
)
_NEW_LINE = re.compile(
    rf"(?:이동\s*평균선?|이평선?|평균선)\s*(?:기간)?\s*(?:은|는|을|를)?\s*(?P<new>\d{{1,3}})\s*일\s*{_LINE_WORD}?(?:으로|로)(?![가-힣])"
)
# "20일선으로 바꾸고" without a word before it names the new line.
_ONE_LINE = re.compile(r"^\s*(?P<new>\d{1,3})\s*일\s*선(?:으로|로)(?![가-힣])")
_ALLOCATION = r"(?:(?:투자\s*)?비중|할당(?:량)?|allocation|position\s*size)"
_STEP_SIZE = re.compile(rf"(?:(?P<one>한\s*번에\s*(?:사는\s*)?)|최대\s*)(?:투자\s*)?비중(?:을|은)?\s*(?P<n>\d+(?:\.\d+)?)\s*{_UNIT}")
_RSI_LEVEL = re.compile(r"rsi\s*(?:조건|기준값|기준|임계값|threshold)?\s*(?:을|를)?\s*(?:to\s*)?(\d+(?:\.\d+)?)(?!\s*일)")
_NEW_RSI_LEVEL = re.compile(r"rsi\s*\d+(?:\.\d+)?\s*으?로\s*$", re.IGNORECASE)
_AI = re.compile(r"(?:\bai|인공지능)\s*(?:검토|검증|확인|신호|signal|review)?")
_KIND_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (r"\brsi", ("rsi",)),
    (r"(?:볼린저(?:\s*밴드)?|\bbollinger(?:\s*bands?)?)", ("bollinger_upper", "bollinger_lower", "bollinger_pct_b")),
    (r"\bmacd", ("macd_hist",)),
    (r"(?:모멘텀|\bmomentum)", ("momentum_pct",)),
    (r"\bema", ("ema",)),
    (r"\bsma", ("sma",)),
)
_PERIOD = re.compile(r"(?:기간|\bperiod)\s*(?:을|를)?\s*(?:to\s*)?(\d{1,3})\s*(?:일|봉|days?|bars?)?")
_DRY_RUN = re.compile(r"(?:신호|알림)만\s*(?:보기|받기|받을래\S*|받고\s*싶\S*|받을게\S*|알려|보내|주고|줘|줄래)?|\bdry[\s_-]?run\b")
_NO_ORDERS = re.compile(r"주문(?:은|을|도)?\s*(?:하지|내지|넣지)\s*(?:는\s*)?(?:말고|말아|마)(?:줘)?")
_APPROVAL = re.compile(r"(?:내\s*)?승인\s*(?:후|모드|필요)(?:\s*주문)?|\bapproval(?:[\s_-]required)?(?:\s*mode)?\b")
_RENAME = re.compile(
    r"^(?:전략\s*)?이름(?:을|를)?\s*(?P<ko>.+?)\s*(?:으로|로)\s*(?:바꿔|바꾸고|변경)(?:\s*(?:해|하고))?(?:\s*(?:줘|주세요))?$"
    r"|^rename\s+(?:it|this|(?:(?:the|this|my)\s+)?(?:workflow|strategy))\s+to\s+(?P<en>.+)$",
    re.IGNORECASE,
)
_MAX_NAME = 128


def _fraction(raw_percent: str) -> str:
    fraction = Decimal(raw_percent) / Decimal("100")
    two_places = fraction.quantize(Decimal("0.01"))
    return str(two_places) if two_places == fraction else format(fraction.normalize(), "f")


def _only[T](items: Sequence[T], ko: str, en: str) -> T:
    if len(items) == 1:
        return items[0]
    if not items:
        raise Refused(f"{with_josa(ko, '을', '를')} 찾지 못했어요.", f"No {en} was found.")
    raise Refused(
        f"{with_josa(ko, '이', '가')} {len(items)}개라 어느 것인지 정할 수 없어요.",
        f"There are {len(items)} matches for {en}, so the target is ambiguous.",
    )


class _ClauseReader:
    """Consumes one clause; whatever is left over must be filler for the clause to count."""

    def __init__(self, text: str) -> None:
        self.rest = text.lower()

    def take(self, pattern: str | re.Pattern[str]) -> re.Match[str] | None:
        match = re.search(pattern, self.rest)
        if match is not None:
            self.rest = f"{self.rest[: match.start()]} {self.rest[match.end() :]}"
        return match

    def leftovers(self) -> list[str]:
        words = re.findall(r"[^\s\"'`!?.~]+", self.rest)
        return [
            w for w in words if w not in _FILLER and _PARTICLE.sub("", w) not in {*_FILLER, ""}
        ]


def _verb_of(clause: str) -> Verb | None:
    found = [verb for verb, pattern in _VERBS if pattern.search(clause.lower())]
    if len(found) > 1:
        raise Refused(
            "한 문장에 추가·삭제·변경이 섞여 있어요.", "The clause mixes add, remove, and change."
        )
    return found[0] if found else None


# In an unquoted name these may be the start of another request rather than part of the name.
_NOT_A_PLAIN_NAME: tuple[str | re.Pattern[str], ...] = (
    r"[,;\n\"'“”「」]|\.\s|\b(?:and|then|also|plus|with|but)\b|&",
    r"(?:고|로|며|면서|그리고|및)(?:\s|$)",
    *(pattern for _, pattern in _VERBS),
    _PCT,
    _DRY_RUN,
    _APPROVAL,
)


def _new_name(text: str) -> str | None:
    """Return the name a rename request gives, or None when `text` is not a rename."""
    match = _RENAME.match(text)
    if match is None:
        return None
    name = (match.group("ko") or match.group("en")).strip()
    if _QUOTED.fullmatch(name):
        name = name[1:-1].strip()
    elif any(re.search(pattern, name.lower()) for pattern in _NOT_A_PLAIN_NAME):
        raise Refused(
            "이름이 어디까지인지 알 수 없어요. 새 이름을 따옴표로 묶어 주세요.",
            "It is unclear where the new name ends. Put the name in quotes.",
        )
    if not 0 < len(name) <= _MAX_NAME:
        raise Refused(
            f"이름은 1~{_MAX_NAME}자여야 해요.", f"A name must be 1 to {_MAX_NAME} characters."
        )
    return name


_INSTEAD = re.compile(r"(?P<head>(?:rsi|알에스아이)\s*(?:기준)?\s*(?:을|를|이|가)?\s*)(?P<old>\d+(?:\.\d+)?)\s*(?:이하|이상|아래|위)?\s*말고\s*(?=\d)", re.IGNORECASE)


def _split_clauses(text: str) -> list[str]:
    """Split a message into clauses without breaking up quoted text."""
    quoted = _QUOTED.findall(text)
    masked = _QUOTED.sub("\ue000", text)
    parts = [part.strip() for part in _CLAUSE_BREAK.split(masked) if part.strip()]
    return [re.sub("\ue000", lambda _: quoted.pop(0) if quoted else "", part) for part in parts]


class _ClauseTranslator:
    def __init__(self, graph: WorkflowGraph, selected_node_id: str | None) -> None:
        self.graph = graph
        self.selected = graph.node_map().get(selected_node_id or "")

    def of_type(self, node_type: str) -> list[WorkflowNodeSpec]:
        if self.selected is not None and self.selected.type == node_type:
            return [self.selected]
        return [n for n in self.graph.nodes if n.type == node_type]

    def indicators(self, kinds: tuple[str, ...]) -> list[WorkflowNodeSpec]:
        return [n for n in self.of_type("indicator") if n.config.get("indicator") in kinds]

    def new_id(self, base: str) -> str:
        taken = self.graph.node_map()
        return next(c for c in (base, *(f"{base}_{i}" for i in range(2, 99))) if c not in taken)

    def sizer_and_signal(self) -> tuple[str, str]:
        sizer = _only(self.of_type("position_sizer"), "주문 비중 노드", "position sizer")
        return sizer.id, _only(self.graph.upstream_ids(sizer.id), "매매 신호", "signal")

    def translate(self, reader: _ClauseReader, verb: Verb | None) -> list[WorkflowPatchOp]:
        for step in (
            self._policy,
            self._guard,
            self._allocation,
            self._relative_size,
            self._line_period,
            self._period,
            self._rsi_level,
            self._order_kind,
            self._ai,
            self._removal,
        ):
            ops = step(reader, verb)
            if ops:
                return ops
        raise Refused(
            "이 말을 앱의 규칙으로 읽지 못했어요.",
            "The app could not read this as a rule.",
        )

    def _policy(self, reader: _ClauseReader, verb: Verb | None) -> list[WorkflowPatchOp]:
        if verb in {"add", "remove"}:
            return []
        if reader.take(_DRY_RUN):
            reader.take(_NO_ORDERS)
            return [SetPolicyOp(execution_policy=ExecutionPolicy.DRY_RUN)]
        if reader.take(_APPROVAL):
            return [SetPolicyOp(execution_policy=ExecutionPolicy.APPROVAL_REQUIRED)]
        return []

    def _guard(self, reader: _ClauseReader, verb: Verb | None) -> list[WorkflowPatchOp]:
        if verb != "remove":
            return self._set_guards(reader)
        keys = [key for key, label in _GUARDS if reader.take(label)]
        reader.take(_EVERY)
        return self.remove_guards(keys) if keys else []

    def remove_guards(self, keys: Sequence[str]) -> list[WorkflowPatchOp]:
        names = {"stop_loss_pct": "손절", "take_profit_pct": "익절", "trailing_stop_pct": "추적 손절"}
        found = {key: _only([g for g in self.of_type("position_guard") if g.config.get(key)], f"{names[key]} 설정", "such guard") for key in keys}
        ops: list[WorkflowPatchOp] = []
        for guard in {g.id: g for g in found.values()}.values():
            gone = [k for k, g in found.items() if g.id == guard.id]
            if any(k not in gone and guard.config.get(k) for k, _ in _GUARDS):
                ops.append(UpdateNodeConfigOp(node_id=guard.id, changes=dict.fromkeys(gone)))
            else:
                ops.append(RemoveNodeOp(node_id=guard.id))
        return ops

    def _set_guards(self, reader: _ClauseReader) -> list[WorkflowPatchOp]:
        """Read "손절 5% 익절 10%" and "5% 손절 10% 익절": from left to right, each number once."""
        changes: dict[str, str] = {}
        while (match := reader.take(_GUARD_LEVEL)) is not None:
            key = next(k for k, _ in _GUARDS if match.group(k) or match.group(f"{k}_after"))
            if key in changes:
                raise Refused(
                    "같은 가드에 값이 두 개예요.", "The clause gives one guard two values."
                )
            changes[key] = _fraction(match.group("level") or match.group("level_before"))
        return self.guard_operations(changes) if changes else []

    def guard_operations(self, changes: Mapping[str, str]) -> list[WorkflowPatchOp]:
        if guards := self.of_type("position_guard"):
            guard = _only(guards, "손절·익절 가드", "position guard")
            return [UpdateNodeConfigOp(node_id=guard.id, changes=dict(changes))]
        sizer_id, signal_id = self.sizer_and_signal()
        ops: list[WorkflowPatchOp] = [
            AddNodeOp(
                node_id=self.new_id("pos_guard"),
                node_type="position_guard",
                config={"source_node_id": signal_id, **changes},
                connect_to=[sizer_id],
            )
        ]
        if self.graph.node_map()[sizer_id].config.get("exit_on_bearish") is False:
            # Such a sizer ignores every sale, also that of a stop.
            ops.append(UpdateNodeConfigOp(node_id=sizer_id, changes={"exit_on_bearish": True}))
            after = read_graph(apply_workflow_patch(self.graph, ops).candidate)
            if after.sells is not False:
                raise Refused(
                    "이 전략은 파는 신호를 쓰지 않게 되어 있어요. 손절을 넣으면 그 신호로도 팔게 돼서 넣지 않았어요.",
                    "This strategy ignores its selling signals. A stop would switch them on as well.",
                )
        return ops

    def _allocation(self, reader: _ClauseReader, verb: Verb | None) -> list[WorkflowPatchOp]:
        if verb in {"add", "remove"}:
            return []
        if (step := reader.take(_STEP_SIZE)) is not None:
            return [self.step_size("tranche_fraction" if step["one"] else "max_equity_fraction", Decimal(step["n"]) / 100)]
        if (by := reader.take(_SIZE_BY)) is not None:
            raise self._unclear_size(Decimal(by.group("by")) / 100, up=re.search(_UP, by.group()) is not None)
        match = reader.take(rf"{_ALLOCATION}{_JOIN}{_PCT}") or reader.take(rf"{_ALLOCATION}{_JOIN}(\d+(?:\.\d+)?)(?:으로|로)?\s*$")
        if match is None:
            return []
        return [self.size(_fraction(match.group(1)))]

    def _unclear_size(self, by: Decimal, *, up: bool) -> Refused:
        """"비중 5% 줄여줘" is a new size of 5%, five points less, or five percent less."""
        sizer = _only(self.of_type("position_sizer"), "주문 비중 노드", "position sizer")
        now = Decimal(str(sizer.config.get("equity_fraction") or 0))
        sizes = dict.fromkeys((now + by if up else now - by, by))
        answers = tuple(f"비중을 {(s * 100).normalize():f}%로 바꿔줘" for s in sizes if 0 < s <= 1 and s != now)
        return Refused(
            f"지금 비중은 {(now * 100).normalize():f}%예요. 얼마로 바꿀지 분명하지 않아요.",
            f"The size is {(now * 100).normalize():f}% now. The new size is not clear.",
            answers,
        )

    def step_size(self, key: str, share: Decimal) -> WorkflowPatchOp:
        sizer = _only(self.of_type("position_sizer"), "주문 비중 노드", "position sizer")
        if sizer.config.get("sizing_mode") != "tranche_of_equity":
            raise Refused("이 전략은 나눠 사지 않아요. 한 번에 사는 전체 비중만 정해요.", "This strategy buys once.", (f"비중을 {_plain_number(share * 100)}%로 바꿔줘",))
        return UpdateNodeConfigOp(node_id=sizer.id, changes={key: _plain_number(share)})

    def size(self, fraction: str) -> WorkflowPatchOp:
        sizer = _only(self.of_type("position_sizer"), "주문 비중 노드", "position sizer")
        mode, percent = sizer.config.get("sizing_mode", "percent_of_equity"), _plain_number(Decimal(fraction) * 100)
        if mode == "fixed_qty":
            # A share of the account in the place of a number of shares.
            return UpdateNodeConfigOp(
                node_id=sizer.id, changes={"sizing_mode": "percent_of_equity", "equity_fraction": fraction, "fixed_quantity": None}
            )
        if mode == "tranche_of_equity":
            raise Refused(
                "이 전략은 여러 번에 나눠 사요. 한 번에 사는 비중인지, 모두 합친 최대 비중인지 말해 주세요.",
                "This strategy buys in steps. Say whether it is the size of one step or the most it holds.",
                (f"한 번에 사는 비중을 {percent}%로 바꿔줘", f"최대 비중을 {percent}%로 바꿔줘"),
            )
        if sizer.config.get("sizing_mode", "percent_of_equity") != "percent_of_equity":
            raise Refused(
                "이 전략은 자산 비율로 주문 수량을 정하지 않아요.",
                "This workflow does not size orders by percent of equity.",
            )
        return UpdateNodeConfigOp(node_id=sizer.id, changes={"equity_fraction": fraction})

    def _relative_size(self, reader: _ClauseReader, verb: Verb | None) -> list[WorkflowPatchOp]:
        """"비중을 반으로 줄여줘": half of what it is now."""
        if verb in {"add", "remove"}:
            return []
        match = reader.take(_HALF_OR_DOUBLE)
        if match is None:
            return []
        reader.take(rf"(?:{_UP}|{_DOWN}){_POLITE}(?:\s*싶(?:은데|어요?))?")
        factor = Decimal("0.5") if match.group("half") else Decimal(2)
        for key, label in _GUARDS:
            if re.match(label, match.group()) is not None:
                guard = _only([g for g in self.of_type("position_guard") if g.config.get(key)], "그 손절·익절 설정", "such guard")
                return self.guard_operations({key: _plain_number(Decimal(str(guard.config[key])) * factor)})
        sizer = _only(self.of_type("position_sizer"), "주문 비중 노드", "position sizer")
        now = sizer.config.get("equity_fraction")
        if sizer.config.get("sizing_mode", "percent_of_equity") != "percent_of_equity" or now is None:
            raise Refused(
                "이 전략은 자산 비율로 주문 수량을 정하지 않아요.",
                "This workflow does not size orders by percent of equity.",
            )
        size = Decimal(str(now)) * factor
        if size > 1:
            raise Refused("지금 비중의 두 배는 100%를 넘어요.", "Twice the size is more than 100%.")
        return [UpdateNodeConfigOp(node_id=sizer.id, changes={"equity_fraction": format(size.normalize(), "f")})]

    def _line_period(self, reader: _ClauseReader, verb: Verb | None) -> list[WorkflowPatchOp]:
        """"120일선을 200일선으로", "이동평균은 200일로": the same line with another period."""
        if verb in {"add", "remove"}:
            return []
        swap = reader.take(_LINE_SWAP)
        if swap is not None:
            about_average = reader.take(r"신고가|최고가|최저가|신저가|고점|저점") is None
            reader.take(r"이동\s*평균선?|이평선?")
            old, days = int(swap["old"]), int(swap["new"])
            if about_average and self.selected is None and (moved := move_line(self.graph, old, days)) is not None:
                return moved
            pool = [n for n in self.of_type("indicator") if n.config.get("period") == old]
            target = _only(pool, f"{old}일 지표", f"indicator over {old} days")
            return [UpdateNodeConfigOp(node_id=target.id, changes={"period": days})]
        match = reader.take(_NEW_LINE) or (reader.take(_ONE_LINE) if verb == "set" else None)
        if match is None:
            return []
        if self.selected is None and (moved := move_line(self.graph, None, int(match["new"]))) is not None:
            return moved
        lines = self.indicators(("sma", "ema"))
        if len(lines) > 1:
            periods = sorted({int(n.config["period"]) for n in lines})
            new = match.group("new")
            raise Refused(
                f"이동평균이 {', '.join(f'{p}일' for p in periods)}로 여러 개라 어느 것인지 알 수 없어요.",
                f"There are averages over {', '.join(map(str, periods))} days. Which one?",
                tuple(f"{p}일선을 {new}일선으로 바꿔줘" for p in periods),
            )
        target = _only(lines, "이동평균 지표", "moving average")
        return [UpdateNodeConfigOp(node_id=target.id, changes={"period": int(match.group("new"))})]

    def _period(self, reader: _ClauseReader, verb: Verb | None) -> list[WorkflowPatchOp]:
        if verb in {"add", "remove"}:
            return []
        match = reader.take(_PERIOD)
        if match is None:
            return []
        named = [kinds for word, kinds in _KIND_WORDS if reader.take(word)]
        pool = self.indicators(named[0]) if named else self.of_type("indicator")
        target = _only(pool, "기간을 바꿀 지표", "indicator to change")
        return [UpdateNodeConfigOp(node_id=target.id, changes={"period": int(match.group(1))})]

    def _rsi_level(self, reader: _ClauseReader, verb: Verb | None) -> list[WorkflowPatchOp]:
        """"RSI 기준을 35로 바꿔줘": the number of the only RSI rule."""
        if verb != "set" or re.search(r"이하|이상|아래|위|넘|미만|초과|below|above|under|over|<|>", reader.rest):
            return []
        level = reader.take(_RSI_LEVEL)
        if level is None:
            return []
        rsi_ids = {n.id for n in self.graph.nodes if n.config.get("indicator") == "rsi"}
        target = _only(
            [n for n in self.of_type("condition_filter") if n.config.get("left_node_id") in rsi_ids],
            "RSI 조건", "RSI condition",
        )  # fmt: skip
        return [UpdateNodeConfigOp(node_id=target.id, changes={"threshold": level.group(1)})]

    def _order_kind(self, reader: _ClauseReader, verb: Verb | None) -> list[WorkflowPatchOp]:
        if verb in {"add", "remove"}:
            return []
        match = reader.take(_ORDER_KIND)
        return self.order_kind("limit" if match.group("limit") else "market") if match is not None else []

    def order_kind(self, kind: str) -> list[WorkflowPatchOp]:
        orders = [n for n in self.graph.nodes if n.type in {"order_intent", "rebalance_allocator", "universe_rank"}]
        return [UpdateNodeConfigOp(node_id=n.id, changes={"order_kind": kind}) for n in orders]

    def _ai(self, reader: _ClauseReader, verb: Verb | None) -> list[WorkflowPatchOp]:
        if verb not in {"add", "remove"} or not reader.take(_AI):
            return []
        reviews = self.of_type("ai_signal")
        if verb == "remove":
            return [RemoveNodeOp(node_id=_only(reviews, "AI 노드", "AI node").id)]
        if reviews:
            raise Refused("AI 검토 노드가 이미 있어요.", "The workflow already has an AI node.")
        sizer_id, signal_id = self.sizer_and_signal()
        return [
            AddNodeOp(
                node_id=self.new_id("ai_guard"),
                node_type="ai_signal",
                config={
                    "source_node_id": signal_id,
                    "prompt": "최근 추세와 리스크를 보수적으로 검토해 매수 신호가 유효한지 판단하세요.",
                    "min_confidence": "0.60",
                    "require_upstream_bullish": True,
                    "non_inverting": True,
                },
                connect_to=[sizer_id],
            )
        ]

    def _removal(self, reader: _ClauseReader, verb: Verb | None) -> list[WorkflowPatchOp]:
        if verb != "remove":
            return []
        for node in sorted(self.graph.nodes, key=lambda n: -len(n.id)):
            if reader.take(rf"(?<![\w-]){re.escape(node.id.lower())}(?![a-z0-9_-])"):
                return [RemoveNodeOp(node_id=node.id)]
        if "가드" in reader.rest or "guard" in reader.rest:
            guards = self.of_type("position_guard")
            return [RemoveNodeOp(node_id=_only(guards, "손절·익절 가드", "position guard").id)]
        return []


def _check_direction(clause: str, graph: WorkflowGraph, ops: Sequence[WorkflowPatchOp]) -> None:
    """Refuse "익절 8%로 올려줘" when it is 10% now: the number and the verb disagree.

    A stop loss is left out, because raising it can mean a higher price or a larger loss.
    """
    up, down = re.search(_UP, clause) is not None, re.search(_DOWN, clause) is not None
    if up == down:
        return
    for op in ops:
        if not isinstance(op, UpdateNodeConfigOp):
            continue
        config = graph.node_map()[op.node_id].config
        for key, value in op.changes.items():
            now = config.get(key)
            if key == "stop_loss_pct" or now is None or not isinstance(value, int | str):
                continue
            try:
                rises = Decimal(value) > Decimal(str(now))
            except InvalidOperation:
                continue
            if rises != up:
                old, new = (
                    f"{_plain_number(Decimal(str(v)) * 100)}%" if key.endswith(("_pct", "_fraction")) else str(v)
                    for v in (now, value)
                )
                raise Refused(
                    f"지금 값은 {old}이고 말한 값은 {new}라서, 올리는지 내리는지 알 수 없어요.",
                    f"The value is {old} now and the new one is {new}, which does not match the verb.",
                    (re.sub(rf"(?:{_UP}|{_DOWN})", "바꿔", clause),),
                )


def _sentence_rules(clause: str, graph: WorkflowGraph) -> list[tuple[str, Fact, Token]]:
    """Read a clause like a strategy sentence. Nothing unless every word of it is read."""
    try:
        traded = read_graph(graph).symbol
    except UnreadableGraph:
        return []
    text = plain_characters(clause)
    for _, pattern in _VERBS:
        # Same length, so that the phrases keep their places.
        text = pattern.sub(lambda m: " " * len(m.group()), text)
    reading = read_about(text, traded)
    if any(t.kind != "unknown" for t in reading.unread) or any(keywords(w) for w in unread_phrases(text, reading.unread)):
        return []
    if Fact("entry_logic", "any") in {f for p in reading.phrases for f in p.facts}:
        raise Refused(
            "'A거나 B'인 조건은 한 번에 넣지 못해요. '~도 사게 해줘'처럼 하나씩 말해 주세요.",
            "Say one condition at a time when any of them is enough.",
        )
    rules = [
        (fact, phrase.token)
        for phrase in reading.phrases
        for fact in phrase.facts
        if fact.slot not in {"symbol", "entry_logic", "splits"}
    ]
    # Each rule is named with the words up to the next one, such as "RSI 30 이하면 사고".
    ends = sorted({len(text), *(token.start for _, token in rules)})
    return [
        (clause[token.start : next(e for e in ends if e > token.start)].strip(" ,."), fact, token)
        for fact, token in rules
    ]


def _plain_number(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _rule_operations(graph: WorkflowGraph, clause: str, fact: Fact, token: Token) -> list[WorkflowPatchOp]:
    """The operations that give the strategy one more setting of a sentence, and nothing else."""
    translator = _ClauseTranslator(graph, None)
    value = fact.value
    if fact.slot in {key for key, _ in _GUARDS}:
        if value is None:
            return translator.remove_guards([fact.slot])
        return translator.guard_operations({fact.slot: _plain_number(value)})
    if fact.slot == "equity_fraction":
        return [translator.size(_plain_number(value))]
    if fact.slot == "order_kind":
        return translator.order_kind(value)
    if fact.slot == "reentry_cooldown_bars":
        guard = _only(translator.of_type("position_guard"), "손절·익절 가드", "position guard")
        return [UpdateNodeConfigOp(node_id=guard.id, changes={"reentry_cooldown_bars": value})]
    if fact.slot in {"entry", "signal_exit", "regime"} and value is not None:
        return signal_operations(graph, wish_of(clause, fact, token))
    raise Refused(
        "이 설정은 말로 바꿀 수 있는 규칙이 없어요.", "The rules cannot change this setting from a sentence."
    )


@dataclass(frozen=True)
class ClauseReading:
    """One request of an edit. It has operations, or a reason why the rules cannot follow it."""

    text: str
    operations: tuple[WorkflowPatchOp, ...] = ()
    refusal: RuleRefusal | None = None
    # The same request for another version of the graph. Raises `WorkflowValidationError`.
    redo: Callable[[WorkflowGraph], tuple[WorkflowPatchOp, ...]] | None = field(default=None, compare=False)
    # Set when no rule can ever do this.
    impossible: Impossible | None = None


def read_edit_clauses(
    graph: WorkflowGraph, message: str, selected_node_id: str | None = None
) -> list[ClauseReading]:
    """Read each clause of an edit in turn, as a change to the result of the clauses before it."""
    text = message.strip().rstrip(".!?~ ")
    try:
        # Read as one rename first: a plain Korean name can contain what looks like a clause break.
        whole = _new_name(text)
    except Refused:
        whole = None
    if whole is not None:
        return [ClauseReading(text, (RenameWorkflowOp(name=whole),))]

    text = _INSTEAD.sub(lambda m: m["head"], text)
    traded = _traded(graph)
    if traded is not None:
        # "하닉 손절 5%" about the strategy on SK하이닉스: the name says nothing more.
        text = without_own_name(text, traded)
    if traded is not None and (clash := contradiction(text, traded)) is not None:
        # The rest of the message may only make sense with this part, so nothing of it is built.
        return [ClauseReading(text, refusal=_refusal_of(text, clash))]
    if traded is not None and (both := both_sides(text, traded)) is not None:
        return _read_one(text, graph, lambda g: _with_bars(g, exchange_both(g, both)))
    clauses = _joined_keeps(_split_clauses(_LIST_WORDS.sub("", text)))
    refused: dict[int, RuleRefusal] = {}

    def refuse(index: int, exc: Refused | WorkflowValidationError) -> None:
        refused[index] = _refusal_of(clauses[index], exc)

    verbs: list[Verb | None] = [None] * len(clauses)
    names: list[str | None] = [None] * len(clauses)
    for index, clause in enumerate(clauses):
        try:
            names[index] = _new_name(clause)
            verbs[index] = _verb_of(clause) if names[index] is None else None
        except Refused as exc:
            refuse(index, exc)

    found: list[ClauseReading] = []
    korean = re.search(r"[가-힣]", text) is not None
    for index, clause in enumerate(clauses):
        # "RSI와 볼린저 추가해줘" states its verb last; "add RSI and Bollinger" states it first.
        following = next((v for v in verbs[index:] if v is not None), None)
        preceding = next((v for v in reversed(verbs[:index]) if v is not None), None)
        verb = (following or preceding) if korean else (verbs[index] or preceding or following)
        if verbs[index] is None and verb in {"add", "remove"} and re.search(_ALLOCATION, clause):
            verb = None  # "조건 하나 붙이고 비중 15%": a size is never added to a strategy.
        if verbs[index] is None and (_DRY_RUN.search(clause) or _APPROVAL.search(clause)):
            verb = None
        if verb is None and _NEW_RSI_LEVEL.search(clause):
            verb = "set"
        if (never := why_impossible(clause)) is not None:
            refusal = RuleRefusal(clause, never.reason_ko, never.reason_en, answers=(never.instead_ko if korean else never.instead_en,))
            found.append(ClauseReading(clause, refusal=refusal, impossible=never))
            continue
        if (name := names[index]) is not None:
            rename = (RenameWorkflowOp(name=name),)
            found.append(ClauseReading(clause, rename, redo=partial(_always, rename)))
            continue
        wishes = _whole_wishes(clause, verb, graph) if index not in refused else []
        if isinstance(wishes, Refused):
            refuse(index, wishes)
            found.append(ClauseReading(clause, refusal=refused[index]))
            continue
        for part, redo in [] if index in refused else wishes or _translations(clause, verb, selected_node_id):
            try:
                ops = redo(graph)
                graph = apply_workflow_patch(graph, list(ops)).candidate
            except (Refused, WorkflowValidationError) as exc:
                refuse(index, exc)
                break
            found.append(ClauseReading(part, ops, redo=_checked(redo)))
        if index in refused and not refused[index].answers:
            read = _named_removal(clause, graph) if verbs[index] == "remove" else _read_as_sentence(clause, graph)
            if isinstance(read, RuleRefusal):
                refused[index] = read
            elif read:
                for reading in read:
                    graph = apply_workflow_patch(graph, list(reading.operations)).candidate
                found += read
                del refused[index]
        if index in refused:
            found.append(ClauseReading(clause, refusal=refused[index]))
    return found


def _read_one(text: str, graph: WorkflowGraph, redo: _Redo) -> list[ClauseReading]:
    try:
        return [ClauseReading(text, redo(graph), redo=_checked(redo))]
    except (Refused, WorkflowValidationError) as exc:
        return [ClauseReading(text, refusal=_refusal_of(text, exc))]


def _traded(graph: WorkflowGraph) -> Symbol | None:
    try:
        return read_graph(graph).symbol
    except UnreadableGraph:
        return None


# -- wishes about a whole side, the market, or the stock ------------------------------------------------

_SELL_RULES = re.compile(r"(?:매도|파는|팔|청산)\s*(?:조건|규칙|신호|기준)?(?:은|는|을|를|도|만)?(?![가-힣])")
_BUY_RULES = re.compile(r"(?:매수|사는|살)\s*(?:조건|규칙|신호|기준)?(?:은|는|을|를|도|만)?(?![가-힣])")
_ONLY_SIGNALS = re.compile(r"신호(?:로|에)(?:\s*의해)?")
_MARKET_RULE = re.compile(r"(?:시장|지수)\s*(?:조건|필터|규칙)?(?:은|는|을|를)?(?![가-힣])|(?:상승장|하락장)\s*(?:조건|필터)")
_NEVER_SELL = re.compile(
    r"(?:그냥\s*)?(?:절대\s*)?팔지\s*(?:는\s*)?(?:말|마|않)\S*(?:\s*(?:계속\s*)?(?:들고|보유|가져)\S*(?:\s*(?:있|가|하)\S*)?(?:\s*해?\s*(?:줘|주세요))?)?"
    r"|(?:그냥\s*)?계속\s*(?:들고|보유|가져)\S*(?:\s*(?:있|가|하)\S*)?(?:\s*해?\s*(?:줘|주세요))?"
)
_LEAVE = re.compile(r"(?:그대로|그냥)\s*(?:둬|두|놔|유지)\S*(?:\s*(?:줘|주세요))?\s*$|유지\S*\s*$")
_NAMED_LINE = re.compile(r"(?P<days>\d{1,3})\s*일\s*(?:선|이평선?|이동\s*평균선?)")


def _joined_keeps(clauses: list[str]) -> list[str]:
    """Leave out what only confirms the clause before it: "파는 조건 다 빼고 | 계속 들고 있게 해줘"."""
    kept: list[str] = []
    for clause in clauses:
        if _LEAVE.search(clause) and re.search(r"\d", clause) is None:
            continue
        if kept and _NEVER_SELL.fullmatch(clause.strip()) and _SELL_RULES.search(kept[-1]) and _verb_or_none(kept[-1]) == "remove":
            continue
        if kept and _NEVER_SELL.fullmatch(kept[-1].strip()) and _SELL_RULES.search(clause) and _verb_or_none(clause) == "remove":
            kept.pop()
        kept.append(clause)
    return kept or clauses


def _verb_or_none(clause: str) -> Verb | None:
    try:
        return _verb_of(clause)
    except Refused:
        return None


_Wishes = list[tuple[str, "_Redo"]]


def _whole_wishes(clause: str, verb: Verb | None, graph: WorkflowGraph) -> _Wishes | Refused:
    """Requests that name a whole side, the market or the stock. Empty for any other clause."""
    traded = _traded(graph)
    spoken = plain_characters(clause)
    if traded is None and (weight := _weight_wish(clause, graph)) is not None:
        return [(clause, partial(_with_weight, *weight))]
    for _, pattern in _VERBS:
        spoken = pattern.sub(lambda m: " " * len(m.group()), spoken)
    try:
        if (only := _ONLY_THIS_STOP.match(plain_characters(clause))) is not None:
            return _only_stop(clause, only, graph)
        if verb == "remove" or _NEVER_SELL.fullmatch(clause.strip()):
            return _removals(clause, spoken, graph)
        if (steps := _IN_STEPS.fullmatch(clause.strip())) is not None:
            count = int(steps["n"]) if steps["n"].isdigit() else _COUNTS[steps["n"]]
            return [(clause, partial(_in_steps, count))]
        if _ALL_AT_ONCE.fullmatch(clause.strip()) or _ANY_ONE.fullmatch(clause.strip()):
            return [(clause, partial(_with_logic, _ANY_ONE.fullmatch(clause.strip()) is not None))]
        if (wait := _WAIT.fullmatch(clause.strip())) is not None:
            return [(clause, partial(_with_wait, int(wait["n"])))]
        if (shares := _BY_SHARES.fullmatch(clause.strip())) is not None:
            return [(clause, partial(_with_shares, int(shares["n"])))]
        stock = stock_named_alone(spoken, traded) if traded is not None and verb in {"set", None} else None
        if stock is not None and re.search(r"(?:으로|로)\s*(?:바꿔|바꾸|변경|교체|해|하)", clause):
            return [(clause, partial(_with_stock, stock))]
        if traded is not None and (swaps := swap_wish(clause, spoken, traded)):
            wish = swaps[0]
            return [(clause, lambda g: _with_bars(g, signal_operations(g, wish)))]
    except Refused as exc:
        return exc
    return []


def _sale_texts(now: Signals | None, graph: WorkflowGraph) -> dict[str, str]:
    """Every rule that sells: the words that remove it, and what it says."""
    found: dict[str, str] = {}
    if now is not None and now.sells:
        found["신호로 파는 조건만 없애줘"] = " / ".join(map(say, now.sells))
    guards = [n.config for n in graph.nodes if n.type == "position_guard"]
    for key, name in (("stop_loss_pct", "손절"), ("take_profit_pct", "익절"), ("trailing_stop_pct", "추적 손절")):
        level = next((g[key] for g in guards if g.get(key)), None)
        if level is not None:
            found[f"{name}만 없애줘"] = f"{name} {_plain_number(Decimal(str(level)) * 100)}%"
    if now is not None and now.market is not None and now.market.on_fail == "exit_all":
        found["시장 조건 없애줘"] = "시장 조건이 깨질 때"
    return found


def _drop_signal_sales(graph: WorkflowGraph) -> tuple[WorkflowPatchOp, ...]:
    now = signals_of(graph)
    if now is None:
        raise Refused("이 전략의 파는 조건은 문장으로 지울 수 없어요. 규칙 화면에서 지울 수 있어요.", "Remove it in the rule itself.")
    if not now.sells:
        raise Refused("신호로 파는 조건이 없어요.", "No signal sells.")
    return tuple(change_signals(graph, replace(now, sells=())))


def _drop_guard(key: str, graph: WorkflowGraph) -> tuple[WorkflowPatchOp, ...]:
    return tuple(_ClauseTranslator(graph, None).remove_guards([key]))


def _drop_market(graph: WorkflowGraph) -> tuple[WorkflowPatchOp, ...]:
    now = signals_of(graph)
    if now is None or now.market is None:
        raise Refused("시장 조건이 없어요.", "There is no market filter.")
    return tuple(change_signals(graph, replace(now, market=None)))


def _with_stock(stock: Symbol, graph: WorkflowGraph) -> tuple[WorkflowPatchOp, ...]:
    """The same rule for another stock."""
    before = read_graph(graph)
    if before.symbol == stock:
        raise Refused(*ALREADY)
    if before.symbol.exchange.is_us != stock.exchange.is_us and before.conditions & {c for c in before.conditions if c.indicator in {"price", "traded_value"}}:
        raise Refused("이 전략의 조건에는 금액이 있어서, 돈의 단위가 다른 종목으로는 바꾸지 않았어요.", "The rule holds an amount of money.")
    ops = [
        UpdateNodeConfigOp(node_id=n.id, changes={"symbol": stock.model_dump(mode="json")})
        for n in graph.nodes
        if n.type == "ohlcv_data" and Symbol.model_validate(n.config["symbol"]) == before.symbol
    ]
    after = read_graph(apply_workflow_patch(graph, list(ops)).candidate)
    if after.symbol != stock or after.facts - before.facts != {Fact("symbol", stock)}:
        raise Refused("이 종목으로는 규칙이 같지 않아서 바꾸지 않았어요.", "The rule would not stay the same for this stock.")
    return tuple(ops)


_ONLY_THIS_STOP = re.compile(
    rf"^\s*(?P<what>{'|'.join(f'(?P<{key}>{label})' for key, label in _GUARDS)}){_JOIN}(?P<n>\d+(?:\.\d+)?)\s*{_UNIT}\s*만\s*(?:남겨|남기고|두고|둬|있으면)\S*(?:\s*(?:줘|주세요|돼|되))?\s*$"
)
_COUNTS = {"두": 2, "세": 3, "네": 4, "다섯": 5}
_IN_STEPS = re.compile(
    r"(?:분할\s*매수(?:로)?\s*)?(?P<n>\d|두|세|네|다섯)\s*번(?:에|으로)?\s*(?:걸쳐\s*)?(?:나눠(?:서)?|나누어(?:서)?|분할(?:해서|로)?)\s*(?:사|매수)\S*(?:\s*(?:줘|해줘|주세요|해))?"
)


def _only_stop(clause: str, found: re.Match[str], graph: WorkflowGraph) -> _Wishes:
    """"익절 20%만 남겨": this stop, and no other rule that sells."""
    key = next(k for k, _ in _GUARDS if found[k])
    change = {key: _fraction(found["n"])}

    def drop(words: str, g: WorkflowGraph) -> tuple[WorkflowPatchOp, ...]:
        # An earlier part of the message may have removed it already.
        return _DROPS[words](g) if words in _sale_texts(signals_of(g), g) else ()

    guards = [n.config for n in graph.nodes if n.type == "position_guard"]
    has_it = any(g.get(key) is not None and Decimal(str(g[key])) == Decimal(change[key]) for g in guards)
    wishes: _Wishes = [] if has_it else [(clause, lambda g: tuple(_ClauseTranslator(g, None).guard_operations(change)))]
    own = {"stop_loss_pct": "손절만 없애줘", "take_profit_pct": "익절만 없애줘", "trailing_stop_pct": "추적 손절만 없애줘"}[key]
    return wishes + [(clause, partial(drop, words)) for words in _sale_texts(signals_of(graph), graph) if words != own]


_ALL_AT_ONCE = re.compile(r"(?:모든|둘\s*다|두|세|사는)?\s*(?:사는\s*)?(?:조건(?:이|을)?)?\s*(?:모두|둘\s*다|다|전부)?\s*맞을\s*때만\s*사(?:게|도록)?(?:\s*(?:바꿔\s*줘?|바꿔줘|해\s*줘?|해줘))?")
_ANY_ONE = re.compile(r"(?:사는\s*)?(?:조건\s*(?:중(?:에)?\s*)?)?(?:하나만|아무거나|하나라도)\s*맞(?:아도|으면)\s*사(?:게|도록)?(?:\s*(?:바꿔\s*줘?|바꿔줘|해\s*줘?|해줘))?")
_BY_SHARES = re.compile(r"(?:한\s*번에\s*)?(?P<n>\d{1,6})\s*주(?:씩|만|로)*\s*(?:만\s*)?(?:사|매수)(?:줘|게|도록|기)?(?:\s*(?:바꿔\s*줘?|바꿔줘|해\s*줘?|해줘))?")


def _with_logic(any_of: bool, graph: WorkflowGraph) -> tuple[WorkflowPatchOp, ...]:
    now = signals_of(graph)
    if now is None or len(now.buys) < 2:
        raise Refused("사는 조건이 하나뿐이라 묶는 방법을 바꿀 것이 없어요.", "There is only one buying condition.")
    return tuple(change_signals(graph, replace(now, any_of=any_of)))


_WAIT = re.compile(r"쿨다운(?:을|은)?\s*(?P<n>\d{1,2})\s*(?:거래)?일(?:로)?(?:\s*(?:바꿔|변경|설정|해))?(?:\s*(?:줘|해줘))?")


def _with_wait(days: int, graph: WorkflowGraph) -> tuple[WorkflowPatchOp, ...]:
    """Days before the strategy buys again. They live with the stops."""
    guards = [n for n in graph.nodes if n.type == "position_guard"]
    if len(guards) != 1:
        raise Refused("다시 사기 전 쉬는 날은 손절이나 익절이 있는 전략에만 정할 수 있어요.", "Only a strategy with a stop has this setting.", ("손절 7% 추가해줘",))
    if days > 60:
        raise Refused("다시 사기 전 쉬는 날은 60거래일까지예요.", "At most 60 days.")
    if guards[0].config.get("reentry_cooldown_bars", 3) == days:
        raise Refused(*ALREADY)
    return (UpdateNodeConfigOp(node_id=guards[0].id, changes={"reentry_cooldown_bars": days}),)


def _with_shares(count: int, graph: WorkflowGraph) -> tuple[WorkflowPatchOp, ...]:
    sizer = _only([n for n in graph.nodes if n.type == "position_sizer"], "주문 비중 노드", "position sizer")
    if not 1 <= count <= 100_000 or sizer.config.get("sizing_mode") == "tranche_of_equity":
        raise Refused("이 전략의 수량은 문장으로 바꾸지 않아요. 규칙 화면에서 바꿀 수 있어요.", "Change the quantity in the rule itself.")
    changes = {"sizing_mode": "fixed_qty", "equity_fraction": None, "fixed_quantity": str(count)}
    return (UpdateNodeConfigOp(node_id=sizer.id, changes=changes),)


def _in_steps(count: int, graph: WorkflowGraph) -> tuple[WorkflowPatchOp, ...]:
    """The same share of the account, bought in `count` equal parts."""
    sizer = _only([n for n in graph.nodes if n.type == "position_sizer"], "주문 비중 노드", "position sizer")
    whole = sizer.config.get("equity_fraction")
    if sizer.config.get("sizing_mode", "percent_of_equity") != "percent_of_equity" or whole is None or not 2 <= count <= 9:
        raise Refused("이 전략은 자산의 한 비중을 여러 번으로 나누는 방식이 아니에요.", "This strategy does not buy one share of the account.")
    part = (Decimal(str(whole)) / count).quantize(Decimal("0.0001"), rounding=ROUND_DOWN)
    changes = {"sizing_mode": "tranche_of_equity", "equity_fraction": None, "tranche_fraction": _plain_number(part), "max_equity_fraction": str(whole)}
    return (UpdateNodeConfigOp(node_id=sizer.id, changes=changes),)


def _weight_wish(clause: str, graph: WorkflowGraph) -> tuple[str, str, str] | None:
    """"SPY 비중을 20%로 올려줘" about a portfolio: the block, the stock and its new share."""
    for node in graph.nodes:
        for name in node.config.get("target_weights", {}):
            rest = without_own_name(clause, Symbol.parse(name))
            if rest == clause.strip():
                continue
            reader = _ClauseReader(rest)
            for _, pattern in _VERBS:
                reader.take(pattern)
            level = reader.take(_SIZE_LEVEL)
            if level is not None and not reader.leftovers():
                return node.id, name, _fraction(level.group(1))
    return None


def _with_weight(node_id: str, name: str, share: str, graph: WorkflowGraph) -> tuple[WorkflowPatchOp, ...]:
    weights = {**graph.node_map()[node_id].config["target_weights"], name: share}
    return (UpdateNodeConfigOp(node_id=node_id, changes={"target_weights": weights}),)


def _removals(clause: str, spoken: str, graph: WorkflowGraph) -> _Wishes:
    """"매도 조건 없애줘", "RSI 매도 빼줘", "거래량 조건 삭제", "시장 조건 없애줘"."""
    now = signals_of(graph)
    condition = read_condition(clause, 0)
    if condition is not None and (end := _ONE_RULE.fullmatch(clause[condition[1] :])) is not None:
        return [(clause, partial(_drop_named, partial(_is_rule, condition[0]), "buy" if end["side"] == "사는" else "sell"))]
    if any(re.search(label, spoken) for _, label in _GUARDS):
        return []
    reader = _ClauseReader(spoken)
    every = reader.take(_EVERY) is not None
    never = reader.take(_NEVER_SELL) is not None
    only_signals = reader.take(_ONLY_SIGNALS) is not None
    kinds = [kinds for word, kinds in _KIND_WORDS if reader.take(word)]
    line = reader.take(_NAMED_LINE)
    if line is None and (market := reader.take(_MARKET_RULE) or reader.take(BENCHMARK)) is not None:
        named = benchmark_of(market.group()) if BENCHMARK.fullmatch(market.group()) else None
        if now is not None and now.market is not None and named not in {None, now.market.benchmark_symbol}:
            raise Refused("그 지수를 보는 조건이 없어요.", "No rule looks at that index.")
        return [] if reader.leftovers() else [(clause, _drop_market)]
    sells = never or reader.take(_SELL_RULES) is not None
    buys = not sells and reader.take(_BUY_RULES) is not None
    if reader.leftovers() or not (sells or buys or kinds or line):
        return []
    if kinds or line is not None:
        period = int(line["days"]) if line is not None else None
        wanted = partial(_is_named, tuple(k for group in kinds for k in group) or ("sma", "ema"), period)
        side: Literal["buy", "sell"] | None = "sell" if sells else "buy" if buys else None
        return [(clause, partial(_drop_named, wanted, side))]
    if buys:
        raise Refused("사는 조건을 모두 없애면 살 일이 없는 전략이 돼요. 다른 조건으로 바꿀 수는 있어요.", "Without a buying rule nothing is bought.", ("사는 조건을 RSI(14)가 30 이하일 때로 바꿔줘",))
    rules = _sale_texts(now, graph)
    if not rules:
        raise Refused("이 전략에는 파는 규칙이 없어요. 지금도 팔지 않아요.", "This strategy has no selling rule.")
    if only_signals:
        return [(clause, _drop_signal_sales)]
    if len(rules) > 1 and not every:
        raise Refused(
            f"파는 규칙이 {len(rules)}개예요: {', '.join(rules.values())}. 어느 것을 없앨지 골라 주세요. 모두 없애면 이 전략은 산 뒤에 스스로 팔지 않아요.",
            f"There are {len(rules)} selling rules. Say which one goes. Without any of them nothing is sold.",
            (*list(rules)[:3], "파는 규칙을 모두 없애줘"),
        )
    return [(clause, _DROPS[words]) for words in rules]


_DROPS: dict[str, _Redo] = {
    "신호로 파는 조건만 없애줘": _drop_signal_sales, "시장 조건 없애줘": _drop_market,
    "손절만 없애줘": partial(_drop_guard, "stop_loss_pct"), "익절만 없애줘": partial(_drop_guard, "take_profit_pct"),
    "추적 손절만 없애줘": partial(_drop_guard, "trailing_stop_pct"),
}  # fmt: skip
BENCHMARK = re.compile(r"(?:s&p\s*500|에스앤피\s*500|나스닥\s*(?:100)?|코스피\s*(?:200)?)\s*(?:조건|필터|규칙)?(?:은|는|을|를)?", re.IGNORECASE)


_ONE_RULE = re.compile(r"(?:만)?\s*(?P<side>사는|파는)\s*조건(?:을|은|만)?\s*(?:없애|빼|지워|삭제)\s*(?:해\s*)?(?:줘|주세요)?")


def _is_rule(named: IndicatorConditionSpec, rule: IndicatorConditionSpec) -> bool:
    return same_condition(named) == rule


def _is_what_goes(named: IndicatorConditionSpec, rule: IndicatorConditionSpec) -> bool:
    """The same rule. Being below a line and crossing below it are one name when a rule goes."""
    if _is_rule(named, rule):
        return True
    lines = [(c.indicator, c.kind, c.period, c.secondary_indicator, c.secondary_period, c.threshold) for c in (named, rule)]
    rising = [c.operator in {"gt", "gte", "crosses_above"} for c in (named, rule)]
    return named.threshold is None and lines[0] == lines[1] and rising[0] == rising[1]


def _is_named(kinds: tuple[str, ...], period: int | None, rule: IndicatorConditionSpec) -> bool:
    named = rule.indicator in kinds or rule.secondary_indicator in kinds
    return named and (period is None or period in {rule.period, rule.secondary_period})


def _drop_named(
    wanted: Callable[[IndicatorConditionSpec], bool], side: Literal["buy", "sell"] | None, graph: WorkflowGraph
) -> tuple[WorkflowPatchOp, ...]:
    now = signals_of(graph)
    if now is None:
        raise Refused("이 전략의 조건은 문장으로 지울 수 없어요. 규칙 화면에서 지울 수 있어요.", "Remove it in the rule itself.")
    buys, sells = [b for b in now.buys if wanted(b)], [s for s in now.sells if wanted(s)]
    if side is None and buys and sells:
        name = say(buys[0])
        raise Refused(
            f"사는 조건({name})과 파는 조건({say(sells[0])})이 모두 그 지표를 봐요. 어느 쪽을 없앨지 말해 주세요.",
            "Both the buying and the selling rule use it. Say which one goes.",
            ("신호로 파는 조건만 없애줘",),
        )
    if (not buys and not sells) or (side == "buy" and not buys) or (side == "sell" and not sells):
        raise Refused("그런 조건을 찾지 못했어요.", "No such condition was found.")
    if sells and side != "buy":
        return tuple(change_signals(graph, replace(now, sells=tuple(s for s in now.sells if s not in sells))))
    left = tuple(b for b in now.buys if b not in buys)
    if not left:
        raise Refused("사는 조건이 이것뿐이라 없애지 않았어요. 다른 조건으로 바꿀 수는 있어요.", "This is the only buying rule.", ("사는 조건을 RSI(14)가 30 이하일 때로 바꿔줘",))
    # A sale that only says that this condition ended goes with it.
    ended = {same_condition(o) for b in buys if (o := opposite(b)) is not None}
    return tuple(change_signals(graph, replace(now, buys=left, any_of=now.any_of and len(left) > 1, sells=tuple(s for s in now.sells if s not in ended))))


_Redo = Callable[[WorkflowGraph], tuple[WorkflowPatchOp, ...]]


def _always(ops: tuple[WorkflowPatchOp, ...], _graph: WorkflowGraph) -> tuple[WorkflowPatchOp, ...]:
    return ops


def _refusal_of(clause: str, exc: Refused | WorkflowValidationError) -> RuleRefusal:
    if isinstance(exc, Refused):
        return RuleRefusal(clause, exc.ko, exc.en, answers=exc.answers)
    return RuleRefusal(
        clause,
        " / ".join(i.message_ko for i in exc.issues) or str(exc),
        " / ".join(i.message_en for i in exc.issues) or str(exc),
    )


def _checked(redo: _Redo) -> _Redo:
    """Outside this module a request that no longer fits is an invalid workflow edit."""

    def run(graph: WorkflowGraph) -> tuple[WorkflowPatchOp, ...]:
        try:
            return redo(graph)
        except (Refused, UnreadableGraph) as exc:
            raise WorkflowValidationError([str(exc)]) from exc

    return run


_SIZE_LEVEL = re.compile(rf"{_ALLOCATION}{_JOIN}{_PCT}")


def _translations(clause: str, verb: Verb | None, selected: str | None) -> list[tuple[str, _Redo]]:
    """The requests in one clause. "손절 5% 익절 10% 비중 20%" holds three, and each stands alone."""
    lowered = clause.lower()
    items = [m for pattern in (_GUARD_LEVEL, _SIZE_LEVEL) for m in pattern.finditer(lowered)]
    if verb != "remove" and len(items) > 1 and len(lowered) == len(clause):
        rest = _ClauseReader("".join(_without(lowered, [m.span() for m in items])))
        for _, pattern in _VERBS:
            rest.take(pattern)
        if not rest.leftovers():
            items.sort(key=lambda m: m.start())
            texts = [clause[m.start() : m.end()].strip() for m in items]
            return [(text, partial(_translate, text, None, selected)) for text in texts]
    return [(clause, partial(_translate, clause, verb, selected))]


def _without(text: str, spans: Sequence[tuple[int, int]]) -> Iterator[str]:
    at = 0
    for start, end in sorted(spans):
        yield text[at:start] + " "
        at = max(at, end)
    yield text[at:]


def _with_bars(graph: WorkflowGraph, ops: Sequence[WorkflowPatchOp]) -> tuple[WorkflowPatchOp, ...]:
    more = enough_bars(apply_workflow_patch(graph, list(ops)).candidate) if ops else []
    known = {op.node_id for op in enough_bars(graph) if isinstance(op, UpdateNodeConfigOp)}
    return (*ops, *(op for op in more if isinstance(op, UpdateNodeConfigOp) and op.node_id not in known))


def _translate(
    clause: str, verb: Verb | None, selected: str | None, graph: WorkflowGraph
) -> tuple[WorkflowPatchOp, ...]:
    reader = _ClauseReader(clause)
    for _, pattern in _VERBS:
        reader.take(pattern)
    ops = _ClauseTranslator(graph, selected).translate(reader, verb)
    unknown = reader.leftovers()
    if unknown:
        raise Refused(
            f"이해하지 못한 표현이 있어요: {', '.join(unknown)}",
            f"These words were not understood: {', '.join(unknown)}",
        )
    _check_direction(clause, graph, ops)
    return _with_bars(graph, ops)


def _named_removal(clause: str, graph: WorkflowGraph) -> list[ClauseReading] | RuleRefusal:
    """"데드크로스 매도 빼줘" names the rule that goes. Read as a sentence it would be added instead."""
    try:
        rules = _sentence_rules(clause, graph)
    except Refused as exc:
        return _refusal_of(clause, exc)
    if len(rules) != 1 or rules[0][1].slot not in {"entry", "signal_exit"}:
        return []
    fact = rules[0][1]
    [read] = _read_one(clause, graph, partial(_drop_named, partial(_is_what_goes, fact.value), "buy" if fact.slot == "entry" else "sell"))
    return read.refusal or [read]


def _read_as_sentence(clause: str, graph: WorkflowGraph) -> list[ClauseReading] | RuleRefusal:
    """One reading for each rule in the clause. All of them, a question, or nothing."""
    found: list[ClauseReading] = []
    try:
        rules = _sentence_rules(clause, graph)
    except Refused as exc:
        return _refusal_of(clause, exc)
    for text, fact, token in rules:
        def redo(current: WorkflowGraph, fact: Fact = fact, token: Token = token) -> tuple[WorkflowPatchOp, ...]:
            return _with_bars(current, _rule_operations(current, clause, fact, token))

        try:
            ops = redo(graph)
            graph = apply_workflow_patch(graph, list(ops)).candidate
        except Refused as exc:
            return _refusal_of(clause, exc)
        except (WorkflowValidationError, UnreadableGraph):
            return []
        found.append(ClauseReading(text if len(rules) > 1 else clause, ops, redo=_checked(redo)))
    return found


# -- choosing a workflow to delete -----------------------------------------------------------

_DELETE_WORDS = re.compile(
    rf"(?:삭제|제거|지워|없애){_POLITE}|(?:영구|완전히|통째로)|\b(?:delete|remove|drop|erase|permanently|completely)\b"
)
_DELETES_WORKFLOW = re.compile(
    r"(?:전략|워크플로우)\s*(?:을|를)?\s*(?:(?:좀|그냥|영구|완전히|통째로|하나|하나만|전부|모두|다)\s*)*(?:삭제|제거|지워|없애)"
    r"|\b(?:delete|remove|drop|erase)\s+(?:(?!\b(?:from|in|of|to|and|node|filter|guard|condition|indicator|stop)\b)[^\s,]+\s+){0,6}(?:workflow|strategy)\b",
    re.IGNORECASE,
)


def asks_to_delete_workflow(message: str) -> bool:
    """True when the thing being deleted is the workflow itself, not a node inside it."""
    return _DELETES_WORKFLOW.search(message) is not None


def find_workflow_to_delete(
    message: str, saved: Sequence[WorkflowGraph], open_workflow_id: str | None
) -> WorkflowGraph | None:
    """Return the one saved workflow the message identifies, or None when it is ambiguous."""

    def leftovers(text: str) -> list[str]:
        reader = _ClauseReader(text)
        while reader.take(_DELETE_WORDS):
            pass
        return reader.leftovers()

    lowered = message.lower()
    named = [
        workflow
        for workflow in saved
        for label in (workflow.name.lower(), workflow.id.lower())
        if label in lowered and not leftovers(lowered.replace(label, " ", 1))
    ]
    if named:
        unique = {workflow.id: workflow for workflow in named}
        return next(iter(unique.values())) if len(unique) == 1 else None
    if leftovers(message):
        return None
    return next((w for w in saved if w.id == open_workflow_id), None)


# -- checking that a new strategy covers the whole request -----------------------------------


def check_create_request(understanding: PromptUnderstanding) -> RuleRefusal | None:
    """Refuse a new strategy when the rules left out a part of the request, and name each part.

    An amount of money is the exception: the reply reports it and asks for a share instead.
    """
    left_out = [phrase for phrase in understanding.not_understood if not is_budget(phrase)]
    if not left_out:
        return None
    ko = "이 부분을 규칙으로 옮기지 못했어요."
    en = "This part could not be turned into a rule."
    first, *rest = (RuleRefusal(phrase, *(explain_unread(phrase) or (ko, en))) for phrase in left_out)
    return replace(first, others=tuple(rest))
