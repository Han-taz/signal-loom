"""All-or-nothing Korean/English edit parser used only when no model answers.

A message is split into clauses. Every word of every clause must be understood, otherwise the
whole message is refused and nothing is proposed.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.domain.errors import WorkflowValidationError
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

Verb = Literal["add", "remove", "set"]


@dataclass(frozen=True)
class RuleEditPlan:
    """Operations for a message whose every clause was understood."""

    operations: list[WorkflowPatchOp]
    clauses: list[str]


@dataclass(frozen=True)
class RuleRefusal:
    """The first clause that could not be followed, and why."""

    clause: str
    reason_ko: str
    reason_en: str


class _Refused(Exception):
    def __init__(self, ko: str, en: str) -> None:
        super().__init__(en)
        self.ko = ko
        self.en = en


_POLITE = r"(?:\s*(?:해|하고|하))?(?:\s*(?:줘요|줘|주세요|주라|줄래|요))?"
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
            rf"(?:삭제|제거|빼고|빼|지워|지우고|없애고|없애|떼고|떼){_POLITE}|\b(?:delete|remove|drop)\b"
        ),
    ),
    (
        "set",
        re.compile(
            rf"(?:바꿔|바꾸고|변경|수정|설정|조정|맞춰|맞추고){_POLITE}|\b(?:set|change|update|adjust|make)\b"
        ),
    ),
)
_CLAUSE_BREAK = re.compile(
    r"\s*[,;\n]\s*(?:and\s+|그리고\s+)?|\.\s+|\s+(?:and\s+then|and|then|그리고|및)\s+"
    r"|(?<=추가하고)\s+|(?<=삭제하고)\s+|(?<=제거하고)\s+|(?<=변경하고)\s+|(?<=수정하고)\s+"
    r"|(?<=설정하고)\s+|(?<=조정하고)\s+|(?<=붙이고)\s+|(?<=넣고)\s+|(?<=달고)\s+|(?<=걸고)\s+"
    r"|(?<=빼고)\s+|(?<=지우고)\s+|(?<=없애고)\s+|(?<=떼고)\s+|(?<=바꾸고)\s+|(?<=맞추고)\s+"
    r"|(?<=[^초])(?:과|와|랑)\s+",
    re.IGNORECASE,
)
_QUOTED = re.compile(r"[\"“][^\"”]+[\"”]|「[^」]+」|(?<!\w)'[^']+'(?![a-zA-Z0-9])")
_FILLER = frozenset(
    [
        "여기에", "여기", "여기서", "이", "그", "현재", "지금", "전략", "워크플로우", "노드", "조건", "가드",
        "필터", "지표", "규칙", "기준", "좀", "하나", "the", "a", "an", "to", "of", "in", "on",
        "for", "from", "it", "its", "my", "this", "that", "please", "node", "filter",
        "guard", "condition", "rule", "strategy", "workflow", "indicator",
    ]
)
_PARTICLE = re.compile(r"(?:으로|에서|을|를|은|는|이|가|에|의|도|로)$")

_PCT = r"[-+]?(\d+(?:\.\d+)?)\s*(?:%|퍼센트|percent)"
_JOIN = r"(?:을|를|은|는)?\s*(?:to|at|of|=|:)?\s*"
_GUARDS: tuple[tuple[str, str], ...] = (
    ("trailing_stop_pct", r"(?:트레일링(?:\s*스[탑톱])?|추적\s*손절|trailing[\s_-]*stop(?:[\s_-]*loss)?)"),
    ("take_profit_pct", r"(?:익절(?:선|가)?|take[\s_-]*profit)"),
    ("stop_loss_pct", r"(?:손절(?:선|가)?|스[탑톱]\s*로스|stop[\s_-]*loss|stop)"),
)
_ALLOCATION = r"(?:(?:투자\s*)?비중|할당(?:량)?|allocation|position\s*size)"
_COMPARISONS = {
    "이하": "lte", "아래": "lte", "<=": "lte", "at most": "lte",
    "미만": "lt", "<": "lt", "below": "lt", "under": "lt",
    "이상": "gte", ">=": "gte", "at least": "gte",
    "초과": "gt", ">": "gt", "above": "gt", "over": "gt",
}  # fmt: skip
_RSI_KO = re.compile(r"rsi(?:\s*\((\d+)\))?\s*(?:가|이|를|을)?\s*(\d+(?:\.\d+)?)\s*(이하|아래|미만|이상|초과)")
_RSI_EN = re.compile(
    r"rsi(?:\s*\((\d+)\))?\s*(<=|<|>=|>|at most|at least|below|under|above|over)\s*(\d+(?:\.\d+)?)"
)
_RSI_LEVEL = re.compile(r"rsi\s*(?:기준값|기준|임계값|threshold)?\s*(?:을|를)?\s*(?:to\s*)?(\d+(?:\.\d+)?)(?!\s*일)")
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
_DRY_RUN = re.compile(r"신호만(?:\s*(?:보기|받기))?|알림만|\bdry[\s_-]?run\b")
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
        raise _Refused(f"{ko}을(를) 찾지 못했어요.", f"No {en} was found.")
    raise _Refused(
        f"{ko}이(가) {len(items)}개라 어느 것인지 정할 수 없어요.",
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
        raise _Refused(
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
        raise _Refused(
            "이름이 어디까지인지 알 수 없어요. 새 이름을 따옴표로 묶어 주세요.",
            "It is unclear where the new name ends. Put the name in quotes.",
        )
    if not 0 < len(name) <= _MAX_NAME:
        raise _Refused(
            f"이름은 1~{_MAX_NAME}자여야 해요.", f"A name must be 1 to {_MAX_NAME} characters."
        )
    return name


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
            self._period,
            self._rsi,
            self._ai,
            self._removal,
        ):
            ops = step(reader, verb)
            if ops:
                return ops
        raise _Refused(
            "연결된 AI 모델 없이 처리할 수 있는 요청이 아니에요.",
            "This request needs a connected AI model.",
        )

    def _policy(self, reader: _ClauseReader, verb: Verb | None) -> list[WorkflowPatchOp]:
        if verb in {"add", "remove"}:
            return []
        if reader.take(_DRY_RUN):
            return [SetPolicyOp(execution_policy=ExecutionPolicy.DRY_RUN)]
        if reader.take(_APPROVAL):
            return [SetPolicyOp(execution_policy=ExecutionPolicy.APPROVAL_REQUIRED)]
        return []

    def _guard(self, reader: _ClauseReader, verb: Verb | None) -> list[WorkflowPatchOp]:
        guards = self.of_type("position_guard")
        for key, label in _GUARDS:
            if verb == "remove":
                if not reader.take(label):
                    continue
                guard = _only([g for g in guards if g.config.get(key)], "해당 가드", "such guard")
                others = [k for k, _ in _GUARDS if k != key and guard.config.get(k)]
                if others:
                    return [UpdateNodeConfigOp(node_id=guard.id, changes={key: None})]
                return [RemoveNodeOp(node_id=guard.id)]
            match = reader.take(rf"{label}{_JOIN}{_PCT}") or reader.take(rf"{_PCT}\s*(?:짜리\s*)?{label}")
            if match is None:
                continue
            value = _fraction(match.group(1))
            if guards:
                guard = _only(guards, "손절·익절 가드", "position guard")
                return [UpdateNodeConfigOp(node_id=guard.id, changes={key: value})]
            sizer_id, signal_id = self.sizer_and_signal()
            return [
                AddNodeOp(
                    node_id=self.new_id("pos_guard"),
                    node_type="position_guard",
                    config={"source_node_id": signal_id, key: value},
                    connect_to=[sizer_id],
                )
            ]
        return []

    def _allocation(self, reader: _ClauseReader, verb: Verb | None) -> list[WorkflowPatchOp]:
        if verb in {"add", "remove"}:
            return []
        match = reader.take(rf"{_ALLOCATION}{_JOIN}{_PCT}")
        if match is None:
            return []
        sizer = _only(self.of_type("position_sizer"), "주문 비중 노드", "position sizer")
        if sizer.config.get("sizing_mode", "percent_of_equity") != "percent_of_equity":
            raise _Refused(
                "이 전략은 자산 비율로 주문 수량을 정하지 않아요.",
                "This workflow does not size orders by percent of equity.",
            )
        return [
            UpdateNodeConfigOp(
                node_id=sizer.id, changes={"equity_fraction": _fraction(match.group(1))}
            )
        ]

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

    def _rsi(self, reader: _ClauseReader, verb: Verb | None) -> list[WorkflowPatchOp]:
        if verb == "remove" or "rsi" not in reader.rest:
            return []
        korean, english = reader.take(_RSI_KO), None
        if korean is None:
            english = reader.take(_RSI_EN)
        match = korean or english
        if verb == "set":
            rsi_ids = {n.id for n in self.graph.nodes if n.config.get("indicator") == "rsi"}
            conditions = [
                n for n in self.of_type("condition_filter") if n.config.get("left_node_id") in rsi_ids
            ]
            target = _only(conditions, "RSI 조건", "RSI condition")
            if match is None:
                level = reader.take(_RSI_LEVEL)
                if level is None:
                    return []
                return [UpdateNodeConfigOp(node_id=target.id, changes={"threshold": level.group(1)})]
            if match.group(1) is not None:
                raise _Refused("RSI 기간은 따로 바꿔 주세요.", "Change the RSI period separately.")
        elif match is None:
            raise _Refused(
                "RSI 기준값이 없어요. 예: RSI 35 이하 조건 추가해줘",
                "The RSI level is missing. Example: Add RSI <= 35 condition",
            )
        level_text, sign = (
            (match.group(2), match.group(3)) if korean else (match.group(3), match.group(2))
        )
        comparison = {"operator": _COMPARISONS[sign], "threshold": level_text}
        if verb == "set":
            return [UpdateNodeConfigOp(node_id=target.id, changes=comparison)]

        data = _only(self.of_type("ohlcv_data"), "시세 데이터 노드", "price data node")
        sizer_id, signal_id = self.sizer_and_signal()
        period = int(match.group(1) or 14)
        indicator_id, condition_id = self.new_id(f"rsi_{period}"), self.new_id("rsi_cond")
        return [
            AddNodeOp(
                node_id=indicator_id,
                node_type="indicator",
                config={"source_node_id": data.id, "indicator": "rsi", "period": period},
            ),
            AddNodeOp(
                node_id=condition_id,
                node_type="condition_filter",
                config={
                    "left_node_id": indicator_id,
                    "left_field": "value",
                    **comparison,
                    "emit_direction": "bullish",
                    "else_direction": "neutral",
                },
            ),
            AddNodeOp(
                node_id=self.new_id("entry_and"),
                node_type="logic_gate",
                config={
                    "operator": "and",
                    "source_node_ids": [signal_id, condition_id],
                    "primary_node_id": signal_id,
                },
                connect_to=[sizer_id],
            ),
        ]

    def _ai(self, reader: _ClauseReader, verb: Verb | None) -> list[WorkflowPatchOp]:
        if verb not in {"add", "remove"} or not reader.take(_AI):
            return []
        reviews = self.of_type("ai_signal")
        if verb == "remove":
            return [RemoveNodeOp(node_id=_only(reviews, "AI 노드", "AI node").id)]
        if reviews:
            raise _Refused("AI 검토 노드가 이미 있어요.", "The workflow already has an AI node.")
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
        for word, kinds in _KIND_WORDS:
            if reader.take(word):
                return [RemoveNodeOp(node_id=_only(self.indicators(kinds), "해당 지표", "such indicator").id)]
        if "가드" in reader.rest or "guard" in reader.rest:
            guards = self.of_type("position_guard")
            return [RemoveNodeOp(node_id=_only(guards, "손절·익절 가드", "position guard").id)]
        return []


def plan_rule_edits(
    graph: WorkflowGraph, message: str, selected_node_id: str | None = None
) -> RuleEditPlan | RuleRefusal:
    """Translate every clause of `message` into operations, or refuse the whole message."""
    text = message.strip().rstrip(".!?~ ")
    try:
        # Read as one rename first: a plain Korean name can contain what looks like a clause break.
        whole = _new_name(text)
    except _Refused:
        whole = None
    if whole is not None:
        return RuleEditPlan([RenameWorkflowOp(name=whole)], [text])

    clauses = _split_clauses(text)
    operations: list[WorkflowPatchOp] = []
    clause = text
    try:
        verbs: list[Verb | None] = []
        names: list[str | None] = []
        for clause in clauses:
            names.append(_new_name(clause))
            verbs.append(_verb_of(clause) if names[-1] is None else None)
        for index, clause in enumerate(clauses):
            if (name := names[index]) is not None:
                operations.append(RenameWorkflowOp(name=name))
                continue
            # "RSI와 볼린저 추가해줘" states its verb last; "add RSI and Bollinger" states it first.
            following = next((v for v in verbs[index:] if v is not None), None)
            preceding = next((v for v in reversed(verbs[:index]) if v is not None), None)
            korean = re.search(r"[가-힣]", text) is not None
            verb = (following or preceding) if korean else (verbs[index] or preceding or following)
            reader = _ClauseReader(clause)
            for _, pattern in _VERBS:
                reader.take(pattern)
            ops = _ClauseTranslator(graph, selected_node_id).translate(reader, verb)
            unknown = reader.leftovers()
            if unknown:
                raise _Refused(
                    f"이해하지 못한 표현이 있어요: {', '.join(unknown)}",
                    f"These words were not understood: {', '.join(unknown)}",
                )
            graph = apply_workflow_patch(graph, ops).candidate
            operations.extend(ops)
    except _Refused as exc:
        return RuleRefusal(clause, exc.ko, exc.en)
    except WorkflowValidationError as exc:
        return RuleRefusal(
            clause,
            " / ".join(i.message_ko for i in exc.issues) or str(exc),
            " / ".join(i.message_en for i in exc.issues) or str(exc),
        )
    if not operations:
        return RuleRefusal(text, "수정할 내용을 찾지 못했어요.", "No edit was found.")
    return RuleEditPlan(operations, clauses)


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

_CREATE_TERMS = re.compile(
    r"(?:krx|nasdaq|nyse|amex)\s*:\s*[a-z0-9.-]+|\d+(?:\.\d+)?\s*만\s*원(?:어치|으로)?|[\d,]{4,}\s*원(?:어치|으로)?"
    r"|\$\s*[\d,.]+|\d+(?:\.\d+)?\s*달러(?:어치)?"
    r"|rsi(?:\s*\(\d+\))?\s*(?:가|이)?\s*(?:\d+(?:\.\d+)?\s*(?:이하|미만|아래|이상|초과|under|below|over|above|<=|>=|<|>))"
    r"|(?:rsi\s*)?(?:과매도|oversold)|(?:sma\s*|ema\s*)?(?:골든\s*크로스|golden\s*cross|데드\s*크로스|dead\s*cross)"
    r"|\d{1,3}일?(?:선|이평)?(?:이|가)?\s*(?:/|과|와|를|을)?\s*\d{1,3}일(?:선|이평)?(?:을|를)?\s*(?=골든|상향|돌파)"
    r"|(?:\d{1,3}일\s*)?(?:신고가|전고점|돈치안|donchian)\s*(?:돌파|상향|breakout)?"
    r"|볼린저\s*(?:밴드\s*)?(?:하단|상단)|bollinger\s*(?:lower|upper)"
    r"|(?:\d{1,3}일\s*)?고점\s*대비\s*-?\d+(?:\.\d+)?%\s*(?:이상\s*)?(?:하락|조정|눌림)?|이격도\s*-?\d+(?:\.\d+)?%(?:\s*이하)?"
    r"|(?:\d{1,3}일\s*)?(?:모멘텀|momentum)\s*\d+(?:\.\d+)?%(?:\s*이상)?"
    r"|(?:손절|익절)(?:선|가)?\s*[-+]?\d+(?:\.\d+)?%|[-+]?\d+(?:\.\d+)?%\s*(?:손절|익절)"
    r"|(?:stop\s*loss|take\s*profit|trailing\s*stop|트레일링(?:\s*스탑)?)\s*[-+]?\d+(?:\.\d+)?%"
    r"|비중\s*\d+(?:\.\d+)?%|\d+(?:\.\d+)?%\s*(?:비중|투자)|ai\s*(?:검토|확인|필터|가드)|시장가|지정가"
)
_CREATE_FILLER = frozenset(
    [
        "만들어줘", "만들어", "만들어주세요", "만들고", "싶어", "새", "새로운", "매수", "매도", "진입", "청산",
        "사고", "팔고", "사줘", "자동매매", "자동", "하는", "하면", "떨어지면", "하락하면", "돌파하면", "일", "때",
        "때는", "이면", "하고", "이고", "그리고", "또는", "혹은", "및", "초안", "짜줘", "build", "create",
        "make", "new", "draft", "strategy", "buy", "sell", "when", "and", "or",
        "with", "if", "entry", "exit", "at",
    ]
)


# Checks on a condition decide whether it must lead to a buy or to a sell.
_SIDES = re.compile(
    r"(?P<entry>rsi(?:\s*\(\d+\))?\s*(?:가|이)?\s*\d+(?:\.\d+)?\s*(?:이하|미만|아래|under|below|<=|<)"
    r"|과매도|oversold|골든\s*크로스|golden\s*cross|신고가|전고점|돈치안|donchian"
    r"|볼린저\s*(?:밴드\s*)?하단|bollinger\s*lower|고점\s*대비|이격도|모멘텀|momentum)"
    r"|(?P<exit>rsi(?:\s*\(\d+\))?\s*(?:가|이)?\s*\d+(?:\.\d+)?\s*(?:이상|초과|over|above|>=|>)"
    r"|데드\s*크로스|dead\s*cross|볼린저\s*(?:밴드\s*)?상단|bollinger\s*upper)"
    r"|(?P<guard>손절|익절|트레일링|stop\s*loss|take\s*profit|trailing\s*stop)"
    r"|(?P<buy>매수|진입|사고|사줘|\b(?:buy|entry)\b)|(?P<sell>매도|청산|팔고|\b(?:sell|exit)\b)"
    r"|(?P<stop>[,;\n]|\.\s|하고|그리고|\band\b)"
)


def _sides_disagree(text: str) -> bool:
    """True when a buy condition is asked to sell, a sell condition to buy, or a sell has no rule.

    The rule compiler picks the side from the condition alone, so it would drop that wish. Korean
    names the action after its condition; English names it before. The nearest one in the same
    clause wins, then the nearest one elsewhere.
    """
    korean = re.search(r"[가-힣]", text) is not None
    marks: list[tuple[int, str]] = []
    clause = 0
    for match in _SIDES.finditer(text):
        if match.lastgroup == "stop":
            clause += 1
        else:
            marks.append((clause, str(match.lastgroup)))
    answered: set[int] = set()
    for index, (own, kind) in enumerate(marks):
        if kind in {"buy", "sell"}:
            continue
        after = [i for i in range(index + 1, len(marks)) if marks[i][1] in {"buy", "sell"}]
        before = [i for i in range(index - 1, -1, -1) if marks[i][1] in {"buy", "sell"}]
        ordered = [*after[:1], *before[:1]] if korean else [*before[:1], *after[:1]]
        action = next((i for i in ordered if marks[i][0] == own), next(iter(ordered), None))
        if action is None:
            continue
        side = marks[action][1]
        if (kind, side) in {("entry", "sell"), ("exit", "buy")}:
            return True
        if side == "sell":
            answered.add(action)
    return any(kind == "sell" and i not in answered for i, (_, kind) in enumerate(marks))


def check_create_request(message: str, symbol_names: Sequence[str]) -> RuleRefusal | None:
    """Refuse a create request that the rule compiler read only in part or on the wrong side."""
    text = message.lower()
    for name in sorted({n.lower() for n in symbol_names if n}, key=len, reverse=True):
        text = text.replace(name, " ")
    reader = _ClauseReader(re.sub(r"[,()·]", " ", _CREATE_TERMS.sub(" ", text)))
    unread = [w for w in reader.leftovers() if w not in _CREATE_FILLER]
    if unread:
        words = ", ".join(unread)
        return RuleRefusal(
            message,
            f"이해하지 못한 표현이 있어요: {words}",
            f"These words were not understood: {words}",
        )
    if _sides_disagree(text):
        return RuleRefusal(
            message,
            "매수 조건과 매도 조건을 구분하지 못했어요. 예: 골든크로스 매수, 데드크로스 매도",
            "It is unclear which condition buys and which one sells. "
            "Example: buy on golden cross, sell on dead cross",
        )
    return None
