"""SignalLoom A2UI Copilot Orchestrator: LLM outputs typed intents; Python generates A2UI v1.0 surfaces.

Safety invariants (B.1, G.6, P.1):
- Zero imports from `app.brokers.*`, `app.engine.execution`, or `app.scheduler`.
- Never submits orders, never enables AUTO/LIVE mode, never modifies Kill Switch.
- Every workflow mutation produces an HMAC-signed `WorkflowPatchProposal` validated by
  `apply_workflow_patch()` BEFORE the user can apply it.
- All financial numbers use exact `Decimal` and string-encoded wire serialization.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.copilot.a2ui import (
    A2UI_CATALOG_ID,
    A2UIActionPayload,
    A2UIComponentNode,
    A2UIEnvelope,
    CreateSurfaceBody,
    DeleteSurfaceBody,
    UpdateComponentsBody,
    UpdateDataModelBody,
)
from app.copilot.agent import PLAIN_REPLY_RULES, run_copilot_agent
from app.copilot.asked_for import (
    is_a_wish_about_the_rule,
    names_a_sale,
    topics_of,
    weakens_protection,
)
from app.copilot.change_set import (
    ChangeSetStore,
    ChangeSetView,
    EditStep,
    NotUnderstood,
    apply_steps,
)
from app.copilot.changes import (
    GUARD_SLOTS,
    changes_between,
    outcome,
    read_or_none,
    rule_sentences,
    selling_rules,
)
from app.copilot.news_answer import asks_only_for_news, fact_tables
from app.copilot.plain_words import plain_words, word_for
from app.copilot.proposals import ProposalRecord, WorkflowPatchProposalStore
from app.copilot.read_back import RequestCheck, check_new, unmet
from app.copilot.rejection_reasons import describe_rejection
from app.copilot.rephrase import Rephrasing, rephrase, sells_after_some_time
from app.copilot.rule_edits import (
    BENCHMARK,
    asks_to_delete_workflow,
    check_create_request,
    find_workflow_to_delete,
)
from app.copilot.settle import EditRequest, NotOffered, Settlement
from app.copilot.share_answers import (
    ShareReport,
    SharesQuestion,
    asks_about_shares,
    guarded_answer,
    names_a_missing_button,
    protect_answer,
    why_not_sold,
)
from app.copilot.skills import SKILL_CATALOG, CopilotSkillSpec
from app.copilot.tool_spec import ToolDefinition
from app.copilot.tools import (
    CopilotDataPorts,
    CopilotToolExecutor,
    ToolCallTrace,
)
from app.copilot.truth import (
    asks_whether_done,
    feature_answer,
    with_app_facts,
    with_the_real_rule,
    without_claims,
)
from app.copilot.turn import (
    ActionOutcome,
    ActionProposal,
    ActionProposalStore,
    PreparedAction,
    StepReporter,
    TurnState,
    TurnStep,
    filter_model,
    ignore_step,
    keep_known_links,
    keep_known_links_in,
)
from app.db.store import StateStore
from app.domain.errors import WorkflowDependencyConflictError, WorkflowValidationError
from app.domain.models import Exchange, Quote, Symbol
from app.domain.receipts import DecisionOutcome
from app.market.symbols import (
    catalog_names,
    lookup_catalog_meta,
    search_symbol_catalog_page,
)
from app.search.models import SearchResult
from app.workflow.compiler import NODE_ENTRY_COND_PREFIX
from app.workflow.dna_parser import (
    RuleStrategy,
    compile_sentence,
    reads_as_strategy,
    stocks_named,
    strategy_from_rules,
    with_rsi_named,
)
from app.workflow.graph_reading import read_graph, why_it_never_buys
from app.workflow.llm import LLMClient
from app.workflow.models import ExecutionPolicy, WorkflowGraph
from app.workflow.patch_ops import (
    UpdateNodeConfigOp,
    WorkflowGraphDiff,
    WorkflowPatchOp,
    apply_workflow_patch,
    compute_workflow_diff,
)
from app.workflow.prompt_reading import explain_unread
from app.workflow.semantic_validator import full_document_hash

logger = logging.getLogger(__name__)

CopilotPage = Literal[
    "/", "/studio", "/gurus", "/settings", "/chart", "/strategies", "/discover"
]
CopilotIntentKind = Literal[
    "create_strategy",
    "edit_workflow",
    "delete_workflow",
    "prepare_order",
    "diagnose_rejections",
    "explain_workflow",
    "general_help",
]

QuoteLookupFn = Callable[[Symbol], Awaitable[Quote | None]]

_KRW_MANWON_RE = re.compile(r"(\d+(?:\.\d+)?)\s*만\s*원")
_KRW_WON_RE = re.compile(r"(\d[\d,]{3,})\s*원")
_USD_BUDGET_RE = re.compile(r"(?:\$\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*달러)")

class OrderDraftPayload(BaseModel):
    """Non-executable manual order draft that fills Dashboard's OrderIntentForm."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    exchange: Exchange
    ticker: str
    name: str
    side: Literal["buy", "sell"] = "buy"
    order_kind: Literal["limit", "market"] = "limit"
    quantity: str
    limit_price: str = ""
    currency: Literal["KRW", "USD"] = "KRW"
    estimated_total: str = ""
    quote_as_of_utc: str | None = None


class CopilotHistoryTurn(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=2000)


class CopilotSelection(BaseModel):
    """The object behind the input chip, for example a failed check or an order."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["symbol", "condition", "strategy", "check", "order"]
    id: str = Field(min_length=1, max_length=64)
    label: str = Field(default="", max_length=200)


class CopilotTurnRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    message: str = Field(min_length=1, max_length=2000)
    page: CopilotPage = "/studio"
    locale: Literal["ko", "en"] = "ko"
    model: str | None = Field(default=None, max_length=200)
    thread_id: str | None = Field(default=None, max_length=64)
    history: list[CopilotHistoryTurn] = Field(default_factory=list, max_length=12)
    active_workflow: WorkflowGraph | None = None
    selected_node_id: str | None = Field(default=None, max_length=64)
    active_symbol: str | None = Field(default=None, max_length=32)
    selection: CopilotSelection | None = None


class CopilotAgentExtras(BaseModel):
    """What a turn adds for the agent pane. Stored with the message."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    # One entry per requested change of the open strategy.
    change_set: ChangeSetView | None = None
    # Parts of the message that led to no change, each with a reason.
    not_understood: list[NotUnderstood] = Field(default_factory=list)
    # What the server found in the proposed graph for each part of the message.
    checks: list[RequestCheck] = Field(default_factory=list)
    # Rules that can never buy, or that something else overrules.
    warnings: list[str] = Field(default_factory=list)
    web_sources: list[SearchResult] = Field(default_factory=list)
    # Actions that wait for the user because web text was read.
    action_proposals: list[ActionProposal] = Field(default_factory=list)
    # Actions that ran at the end of the turn.
    actions: list[ActionOutcome] = Field(default_factory=list)


class CopilotTurnResponse(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    turn_id: str
    thread_id: str | None = None
    intent: CopilotIntentKind
    reply_text: str
    surfaces: list[A2UIEnvelope] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)
    tool_calls: list[ToolCallTrace] = Field(default_factory=list)
    skills_used: list[str] = Field(default_factory=list)
    proposal_id: str | None = None
    proposal_signature: str | None = None
    candidate_graph: WorkflowGraph | None = None
    diff: WorkflowGraphDiff | None = None
    order_draft: OrderDraftPayload | None = None
    delete_target_id: str | None = None
    extras: CopilotAgentExtras = Field(default_factory=CopilotAgentExtras)
    llm_used: bool = False
    model_used: str | None = None


class CopilotActionRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    action: A2UIActionPayload
    locale: Literal["ko", "en"] = "ko"
    thread_id: str | None = Field(default=None, max_length=64)
    active_workflow: WorkflowGraph | None = None


class CopilotActionResponse(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    ok: bool
    action_name: str
    thread_id: str | None = None
    reply_text: str
    surfaces: list[A2UIEnvelope] = Field(default_factory=list)
    applied_graph: WorkflowGraph | None = None
    candidate_graph: WorkflowGraph | None = None
    proposal_id: str | None = None
    proposal_signature: str | None = None
    diff: WorkflowGraphDiff | None = None
    order_draft: OrderDraftPayload | None = None
    deleted_workflow_id: str | None = None


class CopilotThreadSummary(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    thread_id: str
    title: str
    model: str | None = None
    page: str = "/"
    message_count: int = 0
    last_message_preview: str = ""
    created_at_utc: str
    updated_at_utc: str


class CopilotStoredMessage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    message_id: str
    seq: int
    role: Literal["user", "assistant"]
    text: str
    intent: str | None = None
    model_used: str | None = None
    surfaces: list[A2UIEnvelope] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list)
    tool_calls: list[ToolCallTrace] = Field(default_factory=list)
    skills_used: list[str] = Field(default_factory=list)
    order_draft: OrderDraftPayload | None = None
    proposal_id: str | None = None
    proposal_expired: bool = False
    extras: CopilotAgentExtras = Field(default_factory=CopilotAgentExtras)
    # IDs in `extras` that can still be accepted; the rest were used, dropped, or expired.
    open_proposal_ids: list[str] = Field(default_factory=list)
    created_at_utc: str


class CopilotCapabilitiesResponse(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    skills: list[CopilotSkillSpec]
    tools: list[ToolDefinition]


class CopilotThreadDetail(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    thread_id: str
    title: str
    model: str | None = None
    page: str = "/"
    created_at_utc: str
    updated_at_utc: str
    messages: list[CopilotStoredMessage] = Field(default_factory=list)


def _surface_bundle(
    surface_id: str,
    components: list[A2UIComponentNode],
    data_model: dict[str, Any],
) -> list[A2UIEnvelope]:
    return [
        A2UIEnvelope(createSurface=CreateSurfaceBody(surfaceId=surface_id, catalogId=A2UI_CATALOG_ID)),
        A2UIEnvelope(updateComponents=UpdateComponentsBody(surfaceId=surface_id, components=components)),
        A2UIEnvelope(updateDataModel=UpdateDataModelBody(surfaceId=surface_id, path="/", value=data_model)),
    ]


_SHARE_COUNT_RE = re.compile(r"(?<![\d.,])(\d[\d,]*)\s*(?:주(?![가문식])|shares?\b)", re.IGNORECASE)


def _extract_share_count(message: str) -> int | None:
    match = _SHARE_COUNT_RE.search(message)
    count = int(match.group(1).replace(",", "")) if match else 0
    return count if count > 0 else None


def _extract_budget(message: str) -> tuple[Decimal, Literal["KRW", "USD"]] | None:
    m_man = _KRW_MANWON_RE.search(message)
    if m_man:
        try:
            return (Decimal(m_man.group(1)) * Decimal("10000"), "KRW")
        except InvalidOperation:
            pass
    m_won = _KRW_WON_RE.search(message)
    if m_won:
        try:
            return (Decimal(m_won.group(1).replace(",", "")), "KRW")
        except InvalidOperation:
            pass
    m_usd = _USD_BUDGET_RE.search(message)
    if m_usd:
        raw = m_usd.group(1) or m_usd.group(2)
        if raw:
            try:
                return (Decimal(raw), "USD")
            except InvalidOperation:
                pass
    return None


def _detect_symbol_from_text(message: str, fallback_canonical: str | None = None) -> tuple[Symbol, str]:
    if (named := _symbol_in_text(message)) is not None:
        return named
    if fallback_canonical and ":" in fallback_canonical:
        ex, tk = fallback_canonical.split(":", 1)
        try:
            sym = Symbol(exchange=Exchange(ex.strip().upper()), ticker=tk.strip().upper())
            return (sym, sym.ticker)
        except Exception:
            pass
    return (Symbol(exchange=Exchange.KRX, ticker="005930"), "삼성전자")


def _symbol_in_text(message: str) -> tuple[Symbol, str] | None:
    tokens = re.findall(r"[A-Za-z0-9가-힣]{2,}", message)
    for tok in tokens:
        if tok.lower() in {
            "전략",
            "만들어줘",
            "과매도",
            "지정가",
            "시장가",
            "매수",
            "매도",
            "추가",
            "삭제",
            "수정",
            "얼마",
            "지금",
            "준비해줘",
            "거절",
            "설명",
            "노드",
            "손절",
            "익절",
            "비중",
            "자동",
            "주문",
            "당장",
        }:
            continue
        items, _total, _more = search_symbol_catalog_page(tok, limit=1, offset=0)
        if items:
            top = items[0]
            return (top.symbol, top.name_ko)
    return None


_WORKFLOW_INTENTS: frozenset[CopilotIntentKind] = frozenset(
    {"create_strategy", "edit_workflow", "delete_workflow"}
)
_EDIT_WORDS = (
    "추가",
    "붙여",
    "빼줘",
    "제거",
    "삭제",
    "지워",
    "없애",
    "고쳐",
    "바꿔",
    "수정",
    "변경",
    "손절",
    "익절",
    "비중",
    "기간",
    "노드",
    "add ",
    "remove ",
    "delete ",
    "update ",
    "change ",
    "set ",
    "rename",
)


_EDIT_VERBS = ("바꿔", "바꾸", "고쳐", "수정", "변경", "추가", "빼", "삭제", "지워", "올려", "낮춰", "줄여", "늘려", "change", "update", "add ", "remove ", "set ")
# "지정가 매수 전략 만들어줘" names an order type, but it asks for a strategy.
_ASKS_FOR_STRATEGY = re.compile(
    r"전략[을를]?\s*(?:하나\s*|좀\s*|새로\s*)*(?:만들|짜|세워|부탁|초안)|\b(?:create|build|make|draft)\b.*\bstrategy\b"
)


def _asks_for_strategy(message: str, has_workflow: bool) -> bool:
    lower = message.lower()
    if has_workflow and any(verb in lower for verb in _EDIT_VERBS):
        return False
    # "코스피가 120일선 위일 때만 사게 해줘" about an open strategy names the market, not a stock to buy.
    said = BENCHMARK.sub(" ", message) if has_workflow else message
    return _ASKS_FOR_STRATEGY.search(lower) is not None or reads_as_strategy(said, needs_stock=has_workflow)


def _ask_for_a_rule_that_buys(turn_id: str, stock: Symbol, reason: str, ko: bool) -> CopilotTurnResponse:
    """Instead of a strategy that can never buy: one question, with answers to choose from."""
    return CopilotTurnResponse(
        turn_id=turn_id,
        intent="create_strategy",
        reply_text=(
            f"### 언제 살지 하나만 정해 주세요\n\n- {reason}\n- 그래서 전략을 만들지 않았어요. "
            "값이 얼마나 내리거나 오르면 살까요?"
            if ko
            else f"### When should it buy?\n\n- {reason}\n- So no strategy was made. How far should the "
            "price fall or rise before it buys?"
        ),
        suggestions=(
            [f"{lookup_catalog_meta(stock).name_ko} {rule}" for rule in ("20일 고점보다 10% 내리면 조금씩 매수", "RSI 30 이하이면 매수", "200일선 위로 올라오면 매수")]
            if ko
            else [f"{rule} {stock.ticker}" for rule in ("When RSI <= 30 buy", "When the price is above the 200-day average buy")]
        ),
    )


# "리스크 한도 설명해줘" asks what the limits are. "한도에 걸렸어?" asks why an order was refused.
_ASKS_WHY_REFUSED = re.compile(
    r"거절|rejected|왜\s*안|실패\s*이유|(?:한도|리스크|위험|\brisk\b).{0,12}(?:걸리|걸려|걸렸|초과|막)|(?:왜|why).{0,20}(?:한도|\brisk\b)"
)
# "사게 해줄래?" asks for the change, although it ends like a question.
_ASKS_TO_DO = re.compile(r"(?:줄래|주실래|주시겠|줄\s*수\s*있)\S*\s*\?+\s*$")
_LIMITS = re.compile(r"한도|\brisk\s+limits?\b|\blimits\b")
_ORDERS = re.compile(r"살\s|사\s*줘|매수|매도|주문|\border\b|\bbuy\b|\bsell\b")


def _asks_for_limits(lower: str) -> bool:
    return _LIMITS.search(lower) is not None and _ORDERS.search(lower) is None


# "거래량 조건도 만들 수 있어?" asks what the app can do. With a whole rule in it, it asks for the rule.
_ASKS_WHAT_IS_POSSIBLE = re.compile(
    r"(?:할|쓸|넣을|만들|걸|될|볼)\s*수\s*(?:도\s*)?있(?:어|나|을까|는지|습니까|는\s*거)|\b(?:is it possible|can (?:i|you|it))\b"
)


def _asks_what_is_possible(message: str) -> bool:
    lower = message.lower()
    return _ASKS_WHAT_IS_POSSIBLE.search(lower) is not None and strategy_from_rules(message[:1000]) is None


def _classify_intent_deterministic(message: str, has_workflow: bool) -> CopilotIntentKind:
    lower = message.lower()
    if _ASKS_WHY_REFUSED.search(lower):
        return "diagnose_rejections"
    if asks_to_delete_workflow(message):
        return "delete_workflow"
    if _asks_for_strategy(message, has_workflow):
        return "create_strategy"
    if _asks_for_limits(lower) and not has_workflow:
        return "general_help"
    if any(k in lower for k in ("얼마", "현재가", "시세", "quote", "지정가", "살 준비", "매수 준비", "주문 준비", "주문서", "order")):
        return "prepare_order"
    if has_workflow and any(
        k in lower
        for k in (
            "설명",
            "뭐야",
            "어떻게 동작",
            "explain",
            "summarize",
            "요약",
        )
    ):
        return "explain_workflow"
    if has_workflow and any(k in lower for k in _EDIT_WORDS):
        return "edit_workflow"
    if any(k in lower for k in ("만들어", "전략", "과매도", "모멘텀", "골든크로스", "눌림목", "create", "build", "strategy")):
        return "create_strategy"
    return "general_help"


_WATCH_REQUEST_RE = re.compile(
    r"(?:되면|오면|가면|이면|내리면|내려가면|오르면|올라가면|넘으면|떨어지면|도달하면|닿으면|\d\s*(?:시|분)에?)[^.!?\n]{0,20}(?:알려|알림|깨워)"
    r"|(?:감시|알림)\s*(?:을|를)?\s*(?:걸어|만들|추가|등록|설정|지워|삭제|취소|목록)"
    r"|\b(?:alert|notify|remind|tell)\s+me\b[^.!?\n]{0,40}\b(?:when|if|at)\b",
    re.IGNORECASE,
)


_ONE_STOCK_EACH = ("한 전략은 한 종목만 사고팔아요. 종목마다 전략을 하나씩 만들면 돼요.", "One strategy trades one stock. Make one for each.")


def _suggest_model_note(ko: bool, *, connected: bool) -> str:
    if connected:
        return (
            "> 연결된 AI 모델이 이번 요청에 답하지 못해 정해진 문장만 처리했어요. 다른 모델을 고르거나 잠시 뒤 다시 보내 주세요."
            if ko
            else "> The connected AI model did not answer this request, so only fixed sentences were read. Choose another model or try again shortly."
        )
    return (
        "> 지금은 연결된 AI 모델이 없어 정해진 문장만 처리할 수 있어요. 설정에서 모델을 연결하면 자유롭게 요청할 수 있어요."
        if ko
        else "> No AI model is connected, so only fixed phrases work. Connect one in Settings for free-form requests."
    )


_CHECK_LABELS = {
    "done": ("완료", "Done"),
    "differs": ("다르게 만들어짐", "Built differently"),
    "not_checked": ("확인 못 함", "Not checked"),
    "not_asked": ("말하지 않은 내용", "Not asked for"),
}


def _check_lines(checks: Sequence[RequestCheck], warnings: Sequence[str], ko: bool) -> list[str]:
    """One line per check. "완료" means that the server found it in the graph."""
    lines = []
    for check in checks:
        detail = (
            (f"요청: {check.asked} / 만든 전략: {check.built}" if ko else f"asked: {check.asked} / built: {check.built}")
            if check.status == "differs"
            else check.reason
        )
        label = _CHECK_LABELS[check.status][0 if ko else 1]
        lines.append(f"- **[{label}]** {check.text}" + (f" ({detail})" if detail else ""))
    return lines + [f"- **[{'주의' if ko else 'Warning'}]** {warning}" for warning in warnings]


def _workflow_change_surface(
    surface_id: str,
    ko: bool,
    *,
    title: str,
    name: str,
    diff: WorkflowGraphDiff,
    checks: Sequence[RequestCheck],
    proposal: ProposalRecord,
    has_active_schedule: bool,
) -> list[A2UIEnvelope]:
    view = {
        "workflowName": name,
        "changes": diff.summary_ko if ko else diff.summary_en,
        "requests": [
            {
                "text": c.text, "done": c.status == "done", "status": c.status,
                "detail": c.reason if c.status != "differs" else f"{c.asked} → {c.built}",
            }
            for c in checks
            if c.status != "not_asked"
        ],
        "addedNodes": diff.added_nodes,
        "removedNodes": diff.removed_nodes,
        "hasActiveSchedule": has_active_schedule,
        "proposalId": proposal.proposal_id,
        "proposalSignature": proposal.signature,
        "baseHash": diff.base_hash,
    }
    card = A2UIComponentNode(
        id="root",
        component="WorkflowDiffCard",
        props={
            "title": title,
            **{key: {"@path": f"/view/{key}"} for key in view},
            "requestsTitle": (
                "요청별 처리 결과 (만든 전략을 다시 읽어 확인)"
                if ko
                else "Result per request (read back from the strategy)"
            ),
            "applyLabel": "캔버스에 적용" if ko else "Apply to canvas",
            "discardLabel": "취소" if ko else "Discard",
        },
    )
    return _surface_bundle(surface_id, [card], {"view": view})


def _with_outcomes(sentences: Sequence[str], base: WorkflowGraph | None, *, ko: bool) -> str:
    """A numbered list. A change to a strategy also says what comes out of it, read from the graph.

    A model can miss a word such as "only" or "and". The rules that result cannot be misread.
    """
    lines: list[str] = []
    for number, sentence in enumerate(sentences, 1):
        lines.append(f"{number}. {sentence}")
        if base is not None and (result := outcome(base, EditRequest(sentence, base, ko=ko).settle().graph, ko=ko)):
            lines.append(f"   - {result}")
    return "\n".join(lines)


class CopilotService:
    """Conversational A2UI surface generator and workflow proposal coordinator."""

    def __init__(
        self,
        *,
        store: StateStore,
        proposals: WorkflowPatchProposalStore,
        llm: LLMClient | None = None,
        quote_lookup: QuoteLookupFn | None = None,
        ports: CopilotDataPorts | None = None,
    ) -> None:
        self._store = store
        self._proposals = proposals
        self.change_sets = ChangeSetStore()
        self.action_proposals = ActionProposalStore()
        self._llm = llm
        self._quote_lookup = quote_lookup or (ports.get_quote if ports is not None else None)
        effective_ports = (
            ports
            if ports is not None
            else CopilotDataPorts(get_quote=quote_lookup)
        )
        self._tool_executor = CopilotToolExecutor(store=store, ports=effective_ports)
        self._action_tools = {tool.definition.name: tool for tool in effective_ports.actions}

    def get_capabilities(self) -> CopilotCapabilitiesResponse:
        return CopilotCapabilitiesResponse(
            skills=list(SKILL_CATALOG),
            tools=self._tool_executor.definitions(),
        )

    def _has_model(self) -> bool:
        has_provider = getattr(self._llm, "has_any_provider", None)
        return bool(has_provider()) if callable(has_provider) else self._llm is not None

    async def _try_llm_intent(self, req: CopilotTurnRequest) -> dict[str, Any] | None:
        complete_fn = getattr(self._llm, "complete_json", None)
        has_prov_fn = getattr(self._llm, "has_any_provider", None)
        if not callable(complete_fn):
            return None
        if callable(has_prov_fn) and not has_prov_fn():
            return None

        system_prompt = (
            "You classify Korean/English SignalLoom trading assistant messages into a small JSON intent. "
            "Respond ONLY with JSON: "
            '{"intent": "create_strategy"|"edit_workflow"|"delete_workflow"|"prepare_order"|'
            '"diagnose_rejections"|"explain_workflow"|"general_help", '
            '"reply_hint": "short Korean or English 1-sentence acknowledgment"}. '
            "Use 'general_help' for stock analysis ('고려아연 좀 봐줘봐', 'NVDA 어때?'), "
            "account/portfolio questions, guru 13F/market radar queries, web news, price or time "
            "alerts (watches), and open-ended research "
            "so the tool-calling agent can inspect live market data. "
            "Never suggest bypassing risk limits, never propose AUTO execution escalation."
        )
        user_payload = json.dumps(
            {
                "message": req.message,
                "page": req.page,
                "locale": req.locale,
                "has_active_workflow": req.active_workflow is not None,
                "selected_node_id": req.selected_node_id,
            },
            ensure_ascii=False,
        )
        try:
            raw = await complete_fn(
                system_prompt=system_prompt,
                user_prompt=user_payload,
                model=req.model,
                max_tokens=200,
            )
            if not isinstance(raw, str):
                return None
            cleaned = raw.strip()
            if cleaned.startswith("```"):
                lines = cleaned.splitlines()
                cleaned = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
            parsed: Any = json.loads(cleaned)
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None

    def _resolve_model_used(self, requested_model: str | None, *, llm_used: bool) -> str | None:
        if not llm_used:
            return None
        resolver = getattr(self._llm, "resolve_effective_model_ref", None)
        if callable(resolver):
            resolved = resolver(requested_model)
            if isinstance(resolved, str) and resolved:
                return resolved
        return requested_model or None

    async def _try_llm_chat_reply(self, req: CopilotTurnRequest, *, ko: bool) -> str | None:
        complete_text_fn = getattr(self._llm, "complete_text", None)
        has_prov_fn = getattr(self._llm, "has_any_provider", None)
        if not callable(complete_text_fn):
            return None
        if callable(has_prov_fn) and not has_prov_fn():
            return None

        lang_rule = "한국어(존댓말, 간결하고 친근하게)" if ko else "concise, helpful English"
        system_prompt = (
            f"You are SignalLoom AI, a quantitative stock-trading copilot. Reply in {lang_rule}.\n"
            "Formatting rules (IMPORTANT):\n"
            "- ALWAYS format your answer in clean GitHub-flavored Markdown so it is easy to scan.\n"
            "- Use short sections (`###` heading when helpful), bullet lists (`- `), **bold** key terms, "
            "`inline code` for indicators (e.g. `RSI`), and compact Markdown tables for comparisons.\n"
            "- Keep replies concise (typically 3-10 lines, never a dense single-paragraph wall of text).\n"
            f"{PLAIN_REPLY_RULES}"
            "- Safety: Never claim you placed an order or changed risk limits. "
            "SignalLoom always previews changes via cards and requires explicit user confirmation."
        )
        context_bits: list[str] = [f"Current page: {req.page}"]
        if req.active_symbol:
            context_bits.append(f"Active symbol: {req.active_symbol}")
        if req.active_workflow is not None:
            context_bits.append(
                f"Active workflow: {req.active_workflow.name} "
                f"({len(req.active_workflow.nodes)} nodes, policy={req.active_workflow.execution_policy.value})"
            )
        history_lines: list[str] = []
        for prev in req.history[-6:]:
            who = "User" if prev.role == "user" else "Assistant"
            history_lines.append(f"{who}: {prev.text[:600]}")
        history_block = (
            "\nRecent conversation:\n" + "\n".join(history_lines) + "\n"
            if history_lines
            else "\n"
        )
        user_prompt = f"[Context: {' | '.join(context_bits)}]{history_block}User message: {req.message}"
        try:
            raw = await complete_text_fn(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                model=req.model,
                max_tokens=700,
            )
            if isinstance(raw, str) and raw.strip():
                return raw.strip()
            return None
        except Exception:
            return None

    async def list_threads(self, *, limit: int = 30) -> list[CopilotThreadSummary]:
        rows = await self._store.list_copilot_threads(limit=limit)
        return [CopilotThreadSummary.model_validate(r) for r in rows]

    async def get_thread(self, thread_id: str) -> CopilotThreadDetail | None:
        raw = await self._store.get_copilot_thread(thread_id)
        if raw is None:
            return None
        raw_msgs = raw.get("messages")
        parsed_msgs: list[CopilotStoredMessage] = []
        if isinstance(raw_msgs, list):
            for item in raw_msgs:
                if not isinstance(item, dict):
                    continue
                surfaces: list[A2UIEnvelope] = []
                try:
                    raw_surf = json.loads(str(item.get("surfaces_json") or "[]"))
                    if isinstance(raw_surf, list):
                        surfaces = [A2UIEnvelope.model_validate(env) for env in raw_surf]
                except Exception:
                    surfaces = []
                suggestions: list[str] = []
                try:
                    raw_sugg = json.loads(str(item.get("suggestions_json") or "[]"))
                    if isinstance(raw_sugg, list):
                        suggestions = [str(s) for s in raw_sugg if isinstance(s, str)]
                except Exception:
                    suggestions = []
                tool_calls: list[ToolCallTrace] = []
                try:
                    raw_tc = json.loads(str(item.get("tool_calls_json") or "[]"))
                    if isinstance(raw_tc, list):
                        tool_calls = [ToolCallTrace.model_validate(tc) for tc in raw_tc]
                except Exception:
                    tool_calls = []
                skills_used: list[str] = []
                try:
                    raw_sk = json.loads(str(item.get("skills_used_json") or "[]"))
                    if isinstance(raw_sk, list):
                        skills_used = [str(s) for s in raw_sk if isinstance(s, str)]
                except Exception:
                    skills_used = []
                order_draft: OrderDraftPayload | None = None
                raw_draft = item.get("order_draft_json")
                if isinstance(raw_draft, str) and raw_draft.strip():
                    try:
                        order_draft = OrderDraftPayload.model_validate_json(raw_draft)
                    except Exception:
                        order_draft = None
                pid_raw = item.get("proposal_id")
                pid = str(pid_raw) if isinstance(pid_raw, str) and pid_raw else None
                try:
                    extras = CopilotAgentExtras.model_validate_json(str(item.get("agent_json") or "{}"))
                except ValidationError:
                    extras = CopilotAgentExtras()
                proposal_expired = bool(pid and not self._proposals.is_active(pid))
                role_raw = str(item.get("role") or "assistant")
                role: Literal["user", "assistant"] = "user" if role_raw == "user" else "assistant"
                parsed_msgs.append(
                    CopilotStoredMessage(
                        message_id=str(item["message_id"]),
                        seq=int(item["seq"]),
                        role=role,
                        text=str(item["text"]),
                        intent=str(item["intent"]) if item.get("intent") is not None else None,
                        model_used=(
                            str(item["model_used"]) if item.get("model_used") is not None else None
                        ),
                        surfaces=surfaces,
                        suggestions=suggestions,
                        tool_calls=tool_calls,
                        skills_used=skills_used,
                        order_draft=order_draft,
                        proposal_id=pid,
                        proposal_expired=proposal_expired,
                        extras=extras,
                        open_proposal_ids=self._open_ids(extras),
                        created_at_utc=str(item["created_at_utc"]),
                    )
                )
        return CopilotThreadDetail(
            thread_id=str(raw["thread_id"]),
            title=str(raw["title"]),
            model=str(raw["model"]) if raw.get("model") is not None else None,
            page=str(raw.get("page") or "/"),
            created_at_utc=str(raw["created_at_utc"]),
            updated_at_utc=str(raw["updated_at_utc"]),
            messages=parsed_msgs,
        )

    def _open_ids(self, extras: CopilotAgentExtras) -> list[str]:
        ids = [
            p.proposal_id
            for p in extras.action_proposals
            if self.action_proposals.is_pending(p.proposal_id)
        ]
        if extras.change_set and self.change_sets.is_active(extras.change_set.change_set_id):
            ids.append(extras.change_set.change_set_id)
        return ids

    async def delete_thread(self, thread_id: str) -> bool:
        return await self._store.delete_copilot_thread(thread_id)

    async def handle_turn(
        self, req: CopilotTurnRequest, *, on_step: Callable[[TurnStep], None] = ignore_step
    ) -> CopilotTurnResponse:
        """Answer one message. `on_step` hears of each tool call while the turn runs."""
        turn_id = f"turn-{uuid.uuid4().hex[:12]}"
        thread_id = (req.thread_id or "").strip() or f"thr-{uuid.uuid4().hex[:12]}"
        ko = req.locale == "ko"

        # Hydrate recent conversation turns from SQLite if client didn't supply history
        effective_req = req
        stored = await self.get_thread(thread_id) if req.thread_id else None
        if not req.history and stored is not None:
            hydrated = [
                CopilotHistoryTurn(role=m.role, text=(self._what_was_offered(m, req.active_workflow) + m.text)[:1500])
                for m in stored.messages[-6:]
                if m.text.strip()
            ]
            if hydrated:
                effective_req = req.model_copy(update={"history": hydrated})

        det_intent = _classify_intent_deterministic(
            effective_req.message, effective_req.active_workflow is not None
        )
        is_strategy = _asks_for_strategy(
            effective_req.message, effective_req.active_workflow is not None
        )
        edit = (
            EditRequest(
                effective_req.message,
                effective_req.active_workflow,
                effective_req.selected_node_id,
                ko=ko,
            )
            if effective_req.active_workflow is not None
            else None
        )
        # The server has an answer for every part of the edit: a card, a reason or a question.
        edit_is_read = (
            edit is not None
            and not edit.unread
            # The name of a strategy that goes away can read like a rule: "KODEX 200 150일선 위 보유 전략 삭제해줘".
            and not asks_to_delete_workflow(effective_req.message)
            and (bool(edit.steps) or not is_strategy)
            and (not effective_req.message.rstrip().endswith("?") or _ASKS_TO_DO.search(effective_req.message) is not None)
        )
        asks_for_watch = _WATCH_REQUEST_RE.search(effective_req.message) is not None
        # "삼성전자 이번 주 뉴스 알려줘" on a strategy screen is no wish about the rule.
        only_news = asks_only_for_news(effective_req.message)
        asks_what_is_possible = _asks_what_is_possible(effective_req.message) or only_news
        if only_news:
            edit, edit_is_read = None, False
        if edit_is_read:
            det_intent = "edit_workflow"
        elif asks_for_watch or asks_what_is_possible:
            det_intent = "general_help"
        turn = TurnState(
            user_texts=self._user_texts(effective_req, stored),
            # History without a stored chat cannot show that no web text was read, so assume it was.
            web_in_history=(stored is None and bool(req.history))
            or (stored is not None and any(m.extras.web_sources for m in stored.messages)),
            earlier_urls=frozenset(
                source.url for m in (stored.messages if stored else []) for source in m.extras.web_sources
            ),
        )
        # Live steps reach the screen before the finished reply is filtered, so filter each one.
        def send(step: TurnStep) -> None:
            shown = step.model_copy(update={"summary": plain_words(step.summary, ko=ko)})
            on_step(filter_model(shown, turn.known_urls) if turn.has_web_text else shown)

        turn.reporter = StepReporter(send)
        # What the rules read completely needs no model, which could only get it wrong.
        by_rules = strategy_from_rules(effective_req.message[:1000])
        read_whole = edit_is_read or (
            is_strategy and by_rules is not None and by_rules.is_complete
        )
        asks_state = not edit_is_read and asks_whether_done(effective_req.message)
        shares_question = None if read_whole or asks_state else asks_about_shares(effective_req.message)
        about_the_app = None if read_whole or asks_state or shares_question is not None else feature_answer(effective_req.message, ko=ko)
        from_records = asks_state or shares_question is not None or about_the_app is not None
        # What the message is about is clear, so a model is only asked for the sentences.
        is_wish = (
            edit is not None
            and (not effective_req.message.rstrip().endswith("?") or _ASKS_TO_DO.search(effective_req.message) is not None)
            and not (asks_for_watch or asks_what_is_possible)
            and det_intent in {"edit_workflow", "create_strategy", "general_help"}
            and (bool(edit.steps) or is_a_wish_about_the_rule(effective_req.message, edit.unread))
        )
        if is_wish and not is_strategy:
            det_intent = "edit_workflow"
        intent_is_clear = is_wish or (edit is None and is_strategy)
        llm_hint = None if read_whole or from_records or intent_is_clear else await self._try_llm_intent(effective_req)
        llm_used = llm_hint is not None

        intent: CopilotIntentKind = det_intent
        if llm_hint is not None:
            raw_i = llm_hint.get("intent")
            if raw_i in {
                "create_strategy",
                "edit_workflow",
                "delete_workflow",
                "prepare_order",
                "diagnose_rejections",
                "explain_workflow",
                "general_help",
            }:
                # Keyword matches win, except over a model that recognized a workflow change:
                # "change the order type" is an edit, not a manual order.
                keeps_keyword_match = det_intent == "delete_workflow" or (
                    det_intent in {"diagnose_rejections", "prepare_order"}
                    and raw_i not in _WORKFLOW_INTENTS
                )
                # "자동 주문으로 바꿔줘" changes the open strategy; it is not a manual order.
                keeps_keyword_match = keeps_keyword_match or (
                    det_intent == "edit_workflow" and raw_i == "prepare_order"
                )
                # "8만원 되면 알려줘" is a watch, although it names a price.
                keeps_keyword_match = keeps_keyword_match or (
                    asks_for_watch and det_intent == "general_help" and raw_i == "prepare_order"
                )
                # "내 리스크 한도 설명해줘" is about the limits, not about a refused order.
                keeps_keyword_match = keeps_keyword_match or (
                    det_intent == "general_help" and _asks_for_limits(req.message.lower())
                )
                keeps_keyword_match = keeps_keyword_match or (
                    asks_what_is_possible and det_intent == "general_help"
                )
                # A buy rule stays a strategy, whatever the model calls it.
                keeps_keyword_match = keeps_keyword_match or (
                    det_intent == "create_strategy"
                    and raw_i not in _WORKFLOW_INTENTS
                    and is_strategy
                )
                intent = det_intent if keeps_keyword_match else raw_i

        if edit is not None and intent == "delete_workflow" != det_intent and names_a_sale(effective_req.message):
            # "익절 빼고 다 없애" is about the selling rules of the open strategy.
            intent = "edit_workflow"
        if (
            edit is not None
            and intent in {"general_help", "explain_workflow", "prepare_order"}
            and not (asks_for_watch or asks_what_is_possible or det_intent == "prepare_order")
            and not effective_req.message.rstrip().endswith("?")
            and (edit.steps or is_a_wish_about_the_rule(effective_req.message, edit.unread))
        ):
            # A model took such a wish for a question, and the change that the rules had read was lost.
            intent = "edit_workflow"
        if (
            intent == "create_strategy"
            and effective_req.active_workflow is not None
            and not is_strategy
            and (by_rules is None or not stocks_named(BENCHMARK.sub(" ", effective_req.message)))
        ):
            # A rule without a stock, said about an open strategy, is a change to it.
            intent = "edit_workflow"
        if intent == "create_strategy" and by_rules is not None and by_rules.is_complete:
            read_whole = True
        model_used = self._resolve_model_used(effective_req.model, llm_used=llm_used)

        rephrased = (
            await self._say_it_in_sentences(effective_req, ko, None if intent == "create_strategy" else effective_req.active_workflow, turn)
            if intent in {"create_strategy", "edit_workflow"} and not read_whole and not from_records
            else None
        )
        llm_used = llm_used or rephrased is not None
        model_used = self._resolve_model_used(effective_req.model, llm_used=llm_used)

        if asks_state:
            response = await self._answer_state(turn_id, effective_req, stored, ko)
        elif shares_question is not None:
            response = await self._answer_shares(turn_id, effective_req, shares_question, ko)
        elif about_the_app is not None:
            response = CopilotTurnResponse(turn_id=turn_id, intent="general_help", reply_text=about_the_app, suggestions=[])
        elif intent == "create_strategy" and rephrased is not None:
            response = self._offer_sentences(turn_id, "create_strategy", ko, rephrased, self._left_out(effective_req.message, by_rules, ko))
            if effective_req.active_workflow is not None and response.suggestions:
                note = "이 문장은 새 전략을 만들어요. 열어 둔 전략은 바꾸지 않아요." if ko else "This makes a new strategy. The open one does not change."
                response = response.model_copy(update={"reply_text": f"{response.reply_text}\n\n{note}"})
        elif intent == "create_strategy":
            response = await self._handle_create_strategy(
                turn_id, effective_req, ko, llm_used, model_used
            )
        elif intent == "edit_workflow":
            response = await self._handle_edit_workflow(turn_id, effective_req, ko, edit, rephrased)
        elif intent == "delete_workflow":
            response = await self._handle_delete_workflow(turn_id, effective_req, ko)
        elif intent == "prepare_order":
            response = await self._handle_prepare_order(
                turn_id, effective_req, ko, llm_used, model_used
            )
        elif intent == "diagnose_rejections":
            response = await self._handle_diagnose_rejections(
                turn_id, effective_req, ko, llm_used, model_used
            )
        elif intent == "explain_workflow":
            response = self._handle_explain_workflow(
                turn_id, effective_req, ko, llm_used, model_used
            )
        else:
            response = await self._handle_general_help(
                turn_id, effective_req, ko, llm_used, model_used, turn
            )

        if rephrased is not None:
            response = response.model_copy(update={"llm_used": True, "model_used": model_used})

        # Shielded so a stopped turn starts its actions and is saved as a whole, or not at all.
        saved = await asyncio.shield(
            self._finish_turn(turn_id, thread_id, effective_req, response, turn, ko=ko)
        )
        return saved.model_copy(update={"thread_id": thread_id})

    @staticmethod
    def _user_texts(req: CopilotTurnRequest, stored: CopilotThreadDetail | None) -> tuple[str, ...]:
        """The user's own words in this chat, and the stock they have open."""
        earlier = [m.text for m in stored.messages if m.role == "user"] if stored else []
        selected = [req.active_symbol.split(":")[-1]] if req.active_symbol else []
        if req.active_symbol and ":" in req.active_symbol:
            with contextlib.suppress(ValueError):
                selected += catalog_names(Symbol.parse(req.active_symbol))
        return (
            req.message,
            *(h.text for h in req.history if h.role == "user"),
            *earlier,
            *selected,
        )

    async def _finish_turn(
        self,
        turn_id: str,
        thread_id: str,
        req: CopilotTurnRequest,
        response: CopilotTurnResponse,
        turn: TurnState,
        *,
        ko: bool,
    ) -> CopilotTurnResponse:
        """Run or propose what the turn staged, filter the whole reply once, then save it."""
        said = without_claims(response.reply_text) if response.llm_used else response.reply_text
        said, suggestions = await self._without_missing_buttons(said, response) if response.llm_used else (said, response.suggestions)
        claimed = said != response.reply_text.strip() and len(said) < len(response.reply_text.strip())
        proposals: list[ActionProposal] = []
        outcomes: list[ActionOutcome] = []
        for action in turn.staged:
            if turn.has_web_text:
                proposals.append(self.action_proposals.add(action.filtered(turn.known_urls)))
            else:
                outcomes.append(await self._run_action(action))
        lines = [
            *(
                f"> {o.summary_ko if ko else o.summary_en}: "
                + (("시작했어요" if ko else "started") if o.ok else f"{'실패' if ko else 'failed'} ({o.error})")
                for o in outcomes
            ),
            *(
                f"> {p.summary_ko if ko else p.summary_en}: "
                + (
                    "웹 글을 읽은 대화라 바로 시작하지 않았어요. 적용을 눌러야 시작해요."
                    if ko
                    else "not started, because this chat read web text. Accept it to start."
                )
                for p in proposals
            ),
        ]
        if claimed and not lines and response.proposal_id is None:
            lines = ["> 이 답변으로 바뀌거나 시작된 것은 없어요." if ko else "> This answer changed or started nothing."]
        response = response.model_copy(
            update={
                "reply_text": "\n\n".join(filter(None, [said, *lines])),
                "suggestions": suggestions,
                "extras": response.extras.model_copy(
                    update={
                        "web_sources": turn.sources,
                        "action_proposals": proposals,
                        "actions": outcomes,
                    }
                ),
            }
        )
        response = self._in_plain_words(response, ko=ko)
        response = response.model_copy(update={"suggestions": self._that_work(response, req, ko=ko)})
        title = req.message
        if turn.has_web_text:
            response = self._without_web_links(response, turn.known_urls)
            title = keep_known_links(title, turn.known_urls) or req.message[:20]
        await self._persist_turn(turn_id, thread_id, req, response, title=title)
        return response

    @staticmethod
    def _checked_answer(text: str, req: CopilotTurnRequest, *, ko: bool) -> str:
        """A model's answer, with the rule from the graph and the app's own words where it speaks of either."""
        if req.active_workflow is not None:
            # First, so that this never edits the app's own words.
            text = with_the_real_rule(text, req.message, req.active_workflow, ko=ko)
        return with_app_facts(text, req.message, ko=ko)

    async def _without_missing_buttons(self, said: str, response: CopilotTurnResponse) -> tuple[str, list[str]]:
        """A model's advice without buttons that the screens do not show in the state of the records."""
        if not any(names_a_missing_button(text, None) for text in (said, *response.suggestions)):
            return said, response.suggestions
        payload, trace = await self._tool_executor.execute("get_strategy_shares", {})
        report = ShareReport.model_validate(payload["report"]) if trace.ok else None
        lines = [line for line in said.split("\n") if not names_a_missing_button(line, report)]
        return "\n".join(lines).strip(), [s for s in response.suggestions if not names_a_missing_button(s, report)]

    @staticmethod
    def _that_work(response: CopilotTurnResponse, req: CopilotTurnRequest, *, ko: bool) -> list[str]:
        """The one place where a proposed sentence is tried. One that would lead nowhere is not shown."""
        canvas = response.candidate_graph if response.intent == "create_strategy" else req.active_workflow

        def works(sentence: str) -> bool:
            if asks_whether_done(sentence) or asks_about_shares(sentence) is not None:
                return True
            if canvas is not None and (edit := EditRequest(sentence, canvas, ko=ko)).is_followed:
                # A next step that nobody asked for never moves a stop further away.
                looser = any(c.slot in GUARD_SLOTS and weakens_protection(c) for c in changes_between(canvas, edit.settle().graph, ko=ko))
                return response.intent == "edit_workflow" or not looser
            intent = _classify_intent_deterministic(sentence, canvas is not None)
            made = strategy_from_rules(sentence)
            if made is not None:
                return made.is_complete and why_it_never_buys(made.graph) is None
            if intent == "create_strategy":
                return False
            return intent != "edit_workflow" and not (canvas is not None and EditRequest(sentence, canvas, ko=ko).steps)

        return [s for s in dict.fromkeys(response.suggestions) if works(s)]

    @staticmethod
    def _in_plain_words(response: CopilotTurnResponse, *, ko: bool) -> CopilotTurnResponse:
        """The one place where every text a person reads loses internal names (`plain_words.py`).

        Cards and change rows keep theirs: buttons send them back, and the pane has its own words.
        """
        keep_ids = response.intent == "delete_workflow"

        def said(text: str) -> str:
            return plain_words(text, ko=ko, keep_ids=keep_ids)

        extras = response.extras
        return response.model_copy(
            update={
                "reply_text": said(response.reply_text),
                "tool_calls": [
                    call.model_copy(update={"summary": said(call.summary)}) for call in response.tool_calls
                ],
                "extras": extras.model_copy(
                    update={
                        "warnings": [said(warning) for warning in extras.warnings],
                        "not_understood": [
                            part.model_copy(update={"reason": said(part.reason)})
                            for part in extras.not_understood
                        ],
                        "checks": [
                            check.model_copy(
                                update={
                                    "asked": said(check.asked), "built": said(check.built),
                                    "reason": said(check.reason),
                                }
                            )
                            for check in extras.checks
                        ],
                    }
                ),
            }
        )  # fmt: skip

    @staticmethod
    def _without_web_links(
        response: CopilotTurnResponse, known: frozenset[str]
    ) -> CopilotTurnResponse:
        """The one place where a reply loses addresses that web text may have written.

        It runs on the finished reply, after the last line was added. The graph is left out: its
        texts were filtered before the proposal was signed.
        """
        rest = response.model_copy(update={"candidate_graph": None})
        filtered = filter_model(rest, known)
        # A click on a suggestion sends it as the user's own words.
        return filtered.model_copy(
            update={"candidate_graph": response.candidate_graph, "suggestions": []}
        )

    async def _run_action(self, action: PreparedAction) -> ActionOutcome:
        result_id, error = None, None
        try:
            result_id = await self._action_tools[action.tool].run(action)
        except ValueError as exc:
            error = str(exc)
        except Exception:
            logger.exception("Agent action %s failed", action.tool)
            error = "The action failed. See the server log."
        return ActionOutcome(
            tool=action.tool,
            ok=error is None,
            summary_ko=action.summary_ko,
            summary_en=action.summary_en,
            result_id=result_id,
            error=error,
        )

    async def accept_action(self, proposal_id: str) -> ActionOutcome:
        """Run one proposed action after the user accepted it."""
        proposal, action = self.action_proposals.take(proposal_id)
        outcome = await self._run_action(action)
        if not outcome.ok:
            self.action_proposals.restore(proposal, action)
        return outcome

    async def _persist_turn(
        self,
        turn_id: str,
        thread_id: str,
        req: CopilotTurnRequest,
        response: CopilotTurnResponse,
        *,
        title: str,
    ) -> None:
        """Persist the thread with its user and assistant messages in SQLite."""
        await self._store.upsert_copilot_thread(
            thread_id,
            title=title,
            page=req.page,
            model=req.model or response.model_used,
        )
        await self._store.append_copilot_message(
            thread_id=thread_id,
            message_id=f"u-{turn_id}",
            role="user",
            text=req.message,
        )
        await self._store.append_copilot_message(
            thread_id=thread_id,
            message_id=turn_id,
            role="assistant",
            text=response.reply_text,
            intent=response.intent,
            model_used=response.model_used,
            surfaces_json=json.dumps(
                [env.model_dump(mode="json", exclude_none=True) for env in response.surfaces],
                ensure_ascii=False,
            ),
            suggestions_json=json.dumps(response.suggestions, ensure_ascii=False),
            tool_calls_json=json.dumps(
                [tc.model_dump(mode="json") for tc in response.tool_calls],
                ensure_ascii=False,
            ),
            skills_used_json=json.dumps(response.skills_used, ensure_ascii=False),
            order_draft_json=(
                response.order_draft.model_dump_json()
                if response.order_draft is not None
                else None
            ),
            proposal_id=response.proposal_id,
            agent_json=response.extras.model_dump_json(),
        )

    async def _handle_create_strategy(
        self,
        turn_id: str,
        req: CopilotTurnRequest,
        ko: bool,
        llm_used: bool,
        model_used: str | None,
    ) -> CopilotTurnResponse:
        compiled = compile_sentence(req.message)
        understanding = compiled.understanding
        left_out = ("전략에 들어가지 않았어요.", "This is not in the strategy.")
        unread = [
            NotUnderstood(text=phrase, reason=(explain_unread(phrase) or left_out)[0 if ko else 1])
            for phrase in (understanding.not_understood if understanding else ())
        ]
        if (compiled.spec is None or compiled.graph is None) and (named := with_rsi_named(req.message)):
            return CopilotTurnResponse(
                turn_id=turn_id,
                intent="create_strategy",
                reply_text=(
                    f"### 어떤 지표의 숫자인지 알려 주세요\n\n- RSI 값이라면 이렇게 다시 말해 주세요: `{named}`"
                    if ko
                    else f"### Which indicator is the number?\n\n- If you mean RSI, say: `{named}`"
                ),
                suggestions=[named],
                extras=CopilotAgentExtras(not_understood=unread),
                llm_used=llm_used,
                model_used=model_used,
            )
        if compiled.graph is not None and (reason := why_it_never_buys(compiled.graph)) is not None:
            return _ask_for_a_rule_that_buys(turn_id, read_graph(compiled.graph).symbol, reason[0 if ko else 1], ko)
        if compiled.spec is None or compiled.graph is None:
            return CopilotTurnResponse(
                turn_id=turn_id,
                intent="create_strategy",
                reply_text=(
                    f"### 전략 초안을 만들기 위한 정보가 조금 더 필요해요\n\n{compiled.summary_ko}\n\n"
                    "- **종목**: 예) `삼성전자`, `엔비디아(NVDA)`\n"
                    "- **진입 조건**: 예) `RSI 30 이하`, `20일 이동평균 골든크로스`"
                    if ko
                    else "### Need a bit more detail to draft your strategy\n\n"
                    "- **Symbol**: e.g. `NVDA`, `AAPL`, `KRX:005930`\n"
                    "- **Entry rule**: e.g. `RSI <= 30` or `SMA golden cross`"
                ),
                suggestions=(
                    ["엔비디아 200만원어치 RSI 과매도 전략 만들어줘", "삼성전자 5일선 20일선 골든크로스 전략 만들어줘"]
                    if ko
                    else ["Build an NVDA RSI oversold strategy", "Create a Samsung Electronics SMA golden cross strategy"]
                ),
                extras=CopilotAgentExtras(not_understood=unread),
                llm_used=llm_used,
                model_used=model_used,
            )
        if compiled.understanding is not None:
            refused = check_create_request(compiled.understanding)
            if refused is not None:
                parts = [NotOffered(r.clause, r.reason_ko if ko else r.reason_en) for r in (refused, *refused.others)]
                return self._refusal(turn_id, ko, parts, intent="create_strategy")
        budget_info = _extract_budget(req.message)
        spec = compiled.spec
        sym = spec.symbol
        graph = compiled.graph
        # Ensure conversational strategy creation NEVER starts on AUTO
        if graph.execution_policy == ExecutionPolicy.AUTO:
            graph = graph.model_copy(update={"execution_policy": ExecutionPolicy.APPROVAL_REQUIRED})

        # Extract editable initial form defaults
        # The card shows only the settings this strategy has, so that it cannot change another one.
        rsi_val = next(
            (str(c.threshold) for c in spec.entry.conditions if c.indicator == "rsi"), None
        )
        alloc_frac = str(spec.sizing.equity_fraction) if spec.sizing.equity_fraction else None
        surface_id = f"strategy_form_{turn_id}"

        budget_note_ko = ""
        budget_note_en = ""
        if budget_info is not None:
            amt, ccy = budget_info
            formatted_amt = f"{int(amt):,}원" if ccy == "KRW" else f"${amt:,.2f}"
            budget_note_ko = (
                f"말씀하신 금액({formatted_amt})은 현재 비중 기반 규칙으로 자동 변환하지 않고 "
                + (
                    f"아래 비중 슬라이더({int(Decimal(alloc_frac) * 100)}%)로 확인받도록 띄웠어요."
                    if alloc_frac
                    else "말씀하신 다른 크기 설정을 그대로 썼어요."
                )
            )
            budget_note_en = (
                f"Your requested budget ({formatted_amt}) was not silently converted; "
                + (
                    f"confirm the equity allocation ({int(Decimal(alloc_frac) * 100)}%) below."
                    if alloc_frac
                    else "the other size setting of your request is used."
                )
            )

        all_components = [
            A2UIComponentNode(
                id="root",
                component="Card",
                children=[
                    *("title", "note", "symbol"),
                    *(["rsi"] if rsi_val is not None else []),
                    *(["alloc"] if alloc_frac is not None else []),
                    *("policy", "actions"),
                ],
                props={"title": "전략 초안 파라미터 확인" if ko else "Confirm strategy parameters"},
            ),
            A2UIComponentNode(
                id="title",
                component="Text",
                props={"text": {"@path": "/view/headline"}, "emphasis": "strong"},
            ),
            A2UIComponentNode(
                id="note",
                component="Text",
                props={"text": {"@path": "/view/assumptionNote"}, "tone": "secondary"},
            ),
            A2UIComponentNode(
                id="symbol",
                component="MetricRow",
                props={
                    "label": "대상 종목" if ko else "Target stock",
                    "value": {"@path": "/view/symbolLabel"},
                },
            ),
            A2UIComponentNode(
                id="rsi",
                component="DecimalInput",
                props={
                    "label": "진입 RSI 기준값" if ko else "Entry RSI level",
                    "value": {"@path": "/form/threshold"},
                    "min": "5",
                    "max": "95",
                },
            ),
            A2UIComponentNode(
                id="alloc",
                component="AllocationSlider",
                props={
                    "label": "1회 투자 비중 (%)" if ko else "Allocation per trade (%)",
                    "value": {"@path": "/form/equityFraction"},
                },
            ),
            A2UIComponentNode(
                id="policy",
                component="ChoiceGroup",
                props={
                    "label": "주문 방식 (안전 기본값)" if ko else "Execution policy (safe default)",
                    "value": {"@path": "/form/executionPolicy"},
                    "options": [
                        {"value": "DRY_RUN", "label": "신호만 구경하기" if ko else "Signals only"},
                        {
                            "value": "APPROVAL_REQUIRED",
                            "label": "내 승인 후 주문 (권장)" if ko else "Approval required (recommended)",
                        },
                    ],
                },
            ),
            A2UIComponentNode(
                id="actions",
                component="ActionBar",
                props={
                    "primaryLabel": "이 조건으로 초안 만들기" if ko else "Create a draft",
                    "actionName": "preview_strategy_form",
                    "contextBindings": {
                        "prompt": {"@path": "/view/originalPrompt"},
                        "exchange": {"@path": "/form/exchange"},
                        "ticker": {"@path": "/form/ticker"},
                        "proposalId": {"@path": "/view/proposalId"},
                        **({"threshold": {"@path": "/form/threshold"}} if rsi_val is not None else {}),
                        **(
                            {"equityFraction": {"@path": "/form/equityFraction"}}
                            if alloc_frac is not None
                            else {}
                        ),
                        "executionPolicy": {"@path": "/form/executionPolicy"},
                    },
                },
            ),
        ]
        hidden = {
            *(["rsi"] if rsi_val is None else []),
            *(["alloc"] if alloc_frac is None else []),
        }
        components = [c for c in all_components if c.id not in hidden]

        proposal = self._proposals.create(
            kind="workflow_create",
            workflow_id=graph.id,
            base_canvas_hash="",
            candidate_graph=graph,
            candidate_hash=full_document_hash(graph),
        )
        data_model: dict[str, Any] = {
            "view": {
                "headline": compiled.summary_ko if ko else f"{sym.canonical} strategy draft",
                "assumptionNote": (
                    (budget_note_ko if ko else budget_note_en)
                    or (
                        "아래 값을 바로 조정한 뒤 버튼을 누르면 전략 초안에 반영됩니다. 아직 주문은 나가지 않아요."
                        if ko
                        else "Adjust values below and click to load the draft. No orders are submitted."
                    )
                ),
                "symbolLabel": f"{lookup_catalog_meta(sym).name_ko} ({sym.ticker})" if ko else sym.canonical,
                "originalPrompt": req.message,
                "proposalId": proposal.proposal_id,
            },
            "form": {
                "exchange": sym.exchange.value,
                "ticker": sym.ticker,
                **({"threshold": rsi_val} if rsi_val is not None else {}),
                **({"equityFraction": alloc_frac} if alloc_frac is not None else {}),
                "executionPolicy": graph.execution_policy.value,
            },
        }
        found = check_new(req.message, graph, ko=ko)
        details = "\n".join(_check_lines(found.checks, found.warnings, ko))
        return CopilotTurnResponse(
            turn_id=turn_id,
            intent="create_strategy",
            reply_text=(
                f"### {spec.name} (`{sym.canonical}`) 전략 초안 준비 완료\n\n"
                f"{compiled.summary_ko}\n\n{details}\n\n"
                "- 아래 입력 카드의 값을 확인하고 조정한 뒤 초안으로 만드세요."
                if ko
                else f"### Strategy draft ready for `{sym.canonical}`\n\n"
                f"{details}\n\n- Check and adjust the values in the card below before you create the draft."
            ),
            surfaces=_surface_bundle(surface_id, components, data_model),
            suggestions=(
                ["비중을 15%로 바꿔줘"] if any(rule.startswith("손절") for rule in selling_rules(graph, ko=True) or ()) else ["손절 5% 추가해줘", "비중을 15%로 바꿔줘"]
                if ko
                else ["Add a -5% stop loss guard", "Set allocation to 15%"]
            ),
            proposal_id=proposal.proposal_id,
            proposal_signature=proposal.signature,
            candidate_graph=graph,
            extras=CopilotAgentExtras(
                not_understood=unmet(found.checks, ko=ko),
                checks=found.checks,
                warnings=list(found.warnings),
            ),
            llm_used=llm_used,
            model_used=model_used,
        )

    def _refusal(
        self,
        turn_id: str,
        ko: bool,
        refused: Sequence[NotOffered],
        *,
        intent: CopilotIntentKind = "edit_workflow",
    ) -> CopilotTurnResponse:
        examples = (
            ["RSI 35 이하 조건 추가해줘", "손절 5% 추가하고 비중 20%로 바꿔줘", "AI 노드 삭제해줘"]
            if ko
            else ["Add RSI <= 35 condition", "Add 5% stop, set allocation to 20%", "Delete the AI node"]
        )
        return CopilotTurnResponse(
            turn_id=turn_id,
            intent=intent,
            reply_text=(
                "### 요청을 전부 이해하지 못해서 아무것도 바꾸지 않았어요\n\n"
                f"{_suggest_model_note(ko, connected=self._has_model())}"
                if ko
                else "### I did not understand all of that, so nothing was changed\n\n"
                f"{_suggest_model_note(ko, connected=self._has_model())}"
            ),
            suggestions=[a for r in refused for a in r.answers][:4] or (examples if intent == "edit_workflow" else []),
            extras=CopilotAgentExtras(
                not_understood=[
                    NotUnderstood(text=r.text, reason=r.reason) for r in refused
                ]
            ),
        )

    async def _saved_workflows(self) -> list[WorkflowGraph]:
        saved: list[WorkflowGraph] = []
        for raw in await self._store.list_workflow_jsons(limit=500):
            try:
                saved.append(WorkflowGraph.model_validate_json(raw))
            except ValidationError:
                logger.warning("Skipped a stored workflow that no longer matches the graph schema.")
        return saved

    async def _say_it_in_sentences(
        self, req: CopilotTurnRequest, ko: bool, base: WorkflowGraph | None, turn: TurnState
    ) -> Rephrasing | None:
        """The wish in the reader's own sentences, from a model. None when no model answered."""
        return await rephrase(
            self._llm, req.message, base=base, model=req.model, ko=ko,
            history=[{"role": h.role, "text": h.text[:600]} for h in req.history[-6:]],
            clean=lambda reply: keep_known_links_in(reply, turn.known_urls) if turn.has_web_text else reply,
        )  # fmt: skip

    @staticmethod
    def _left_out(message: str, by_rules: RuleStrategy | None, ko: bool) -> list[NotUnderstood]:
        """What the reader could not use of a new strategy, with the reason."""
        if len(stocks_named(message)) > 1:
            return [NotUnderstood(text=message.strip()[:300], reason=_ONE_STOCK_EACH[0 if ko else 1])]
        parts = by_rules.left_out if by_rules is not None else (message.strip()[:300],)
        default = ("앱의 규칙으로 읽지 못한 말이에요.", "The app could not read this as a rule.")
        return [NotUnderstood(text=part, reason=(explain_unread(part) or default)[0 if ko else 1]) for part in parts]

    @staticmethod
    def _offer_sentences(
        turn_id: str,
        intent: CopilotIntentKind,
        ko: bool,
        found: Rephrasing,
        left_out: Sequence[NotUnderstood],
        base: WorkflowGraph | None = None,
    ) -> CopilotTurnResponse:
        """The wish in the app's words. Nothing is built until the user sends one of the sentences."""
        listed = _with_outcomes(found.sentences, base, ko=ko)
        cannot = ", ".join(f"'{words}'" for words in found.left_out)
        reasons = [r for r in left_out if found.kind != "same" or r.reason in _ONE_STOCK_EACH]
        if not found.sentences:
            text = (
                "말한 뜻을 앱의 규칙으로 옮기지 못해서 아무것도 만들지 않았어요. 이유는 아래에 적었어요."
                if ko
                else "This could not be put into the app's rules, so nothing was made. The reasons are below."
            )
        elif found.kind == "same" and base is not None:
            text = (
                f"이런 뜻으로 읽었어요. 아래 결과가 말한 것과 같은지 확인해 주세요:\n\n{listed}\n\n맞으면 눌러 주세요. 누르기 전에는 아무것도 바뀌지 않아요."
                if ko
                else f"This is one reading of it. Check that the result is what you said:\n\n{listed}\n\nPress it if it is right. Nothing changes before that."
            )
        elif found.kind == "same":
            text = (
                f"이렇게 이해했습니다:\n\n{listed}\n\n맞으면 아래에서 눌러 주세요. 누르기 전에는 아무것도 바뀌지 않아요."
                if ko
                else f"This is how it was understood:\n\n{listed}\n\nPress it below if it is right. Nothing changes before that."
            )
        elif found.kind == "choice":
            text = (
                f"말한 그대로 옮길 수 있는 규칙을 찾지 못했어요. 말한 것과 다를 수 있는 예시예요:\n\n{listed}\n\n숫자는 예시예요. 하나를 누르면 그대로 바꿀 내용을 보여 드려요."
                if ko
                else f"No rule was found for these words. These are examples and may differ from what you said:\n\n{listed}\n\nThe numbers are examples. Press one to see the change."
            )
        else:
            text = (
                f"말한 그대로는 만들 수 없어요. 뜻이 가까운 문장이에요:\n\n{listed}\n\n말한 것과 다른 부분이 있으니 읽어 보고 눌러 주세요."
                if ko
                else f"It cannot be built exactly as you said it. The closest sentence:\n\n{listed}\n\nIt differs from your words, so read it before you press it."
            )
        if cannot:
            text += f"\n\n이 문장에 없는 말: {cannot}" if ko else f"\n\nNot in the sentence: {cannot}"
        # With the whole wish in one sentence there is nothing left that was not understood.
        return CopilotTurnResponse(
            turn_id=turn_id, intent=intent, reply_text=text, suggestions=list(found.sentences),
            extras=CopilotAgentExtras(not_understood=reasons if found.sentences else list(left_out)),
        )  # fmt: skip

    async def _handle_edit_workflow(
        self,
        turn_id: str,
        req: CopilotTurnRequest,
        ko: bool,
        edit: EditRequest | None,
        rephrased: Rephrasing | None,
    ) -> CopilotTurnResponse:
        if req.active_workflow is None or edit is None:
            return CopilotTurnResponse(
                turn_id=turn_id,
                intent="edit_workflow",
                reply_text=(
                    "### 열려 있는 전략이 없어요\n\n"
                    "- **전략** 화면에서 기존 전략을 열거나, 지금 바로 새 전략 초안을 만들어 시작해 보세요."
                    if ko
                    else "### No active workflow open\n\n"
                    "- Open a workflow in **Strategies** or ask me to draft a new strategy first."
                ),
                suggestions=(
                    ["엔비디아 200만원어치 RSI 과매도 전략 만들어줘"]
                    if ko
                    else ["Build an NVDA RSI oversold strategy"]
                ),
            )
        cards = edit.settle()
        if rephrased is None:
            if edit.unread and not self._has_model():
                # Rules that understood half a sentence without a model behind them may have misread it.
                return self._refusal(turn_id, ko, cards.refused)
            return await self._edit_reply(turn_id, ko, req.active_workflow, cards, more=edit.ideas() if edit.unread else ())
        if edit.steps and not (rephrased.kind == "same" and rephrased.sentences):
            return await self._edit_reply(turn_id, ko, req.active_workflow, cards, more=rephrased.sentences)
        reasons = [NotUnderstood(text=r.text, reason=r.reason) for r in cards.refused]
        if not rephrased.sentences:
            examples = edit.ideas() if not topics_of(req.message) and not sells_after_some_time(req.message) else ()
            rephrased = replace(rephrased, kind="choice", sentences=examples) if examples else rephrased
        elif rephrased.kind == "choice" and len(rephrased.sentences) == 1:
            rephrased = replace(rephrased, sentences=tuple(dict.fromkeys((*rephrased.sentences, *edit.ideas())))[:3])
        response = self._offer_sentences(turn_id, "edit_workflow", ko, rephrased, reasons, req.active_workflow)
        answers = [a for r in cards.refused for a in r.answers]
        shown = list(dict.fromkeys([*response.suggestions, *answers]))[:4]
        text = response.reply_text
        if added := [a for a in shown if a not in response.suggestions]:
            title = "다른 선택과, 지금 전략에 적용한 결과예요" if ko else "Other choices, with the result for the strategy as it is now"
            text += f"\n\n{title}:\n\n{_with_outcomes(added, req.active_workflow, ko=ko)}"
        return response.model_copy(update={"reply_text": text, "suggestions": shown})

    async def _edit_reply(
        self, turn_id: str, ko: bool, base: WorkflowGraph, cards: Settlement, *, more: Sequence[str] = ()
    ) -> CopilotTurnResponse:
        """The cards of an edit, or the reasons why there is none. `more` are sentences for the rest."""
        left_out = [NotUnderstood(text=r.text, reason=r.reason) for r in cards.refused]
        answers = list(dict.fromkeys([*(a for r in cards.refused for a in r.answers), *more]))[:4]
        checks = [RequestCheck(text=s.request, status="done") for s in cards.steps] + [RequestCheck(text=r.text, status="not_checked", reason=r.reason) for r in cards.refused]
        extras = CopilotAgentExtras(not_understood=left_out, checks=checks, warnings=list(cards.warnings))
        offers = ""
        if answers:
            rest = "고를 수 있는 문장과, 지금 전략에 적용한 결과예요" if ko else "Sentences to choose from, with the result for the strategy as it is now"
            offers = f"\n\n{rest}:\n\n{_with_outcomes(answers, base, ko=ko)}"
        if not cards.steps:
            return CopilotTurnResponse(
                turn_id=turn_id,
                intent="edit_workflow",
                reply_text=((
                    "아무것도 바꾸지 않았어요. 이유와 대신 할 수 있는 말을 아래에 적었어요."
                    if answers
                    else "아무것도 바꾸지 않았어요. 이유는 아래에 적었어요."
                )
                if ko
                else "Nothing was changed. The reason is below.") + offers,
                suggestions=answers,
                extras=extras,
            )
        response = await self._propose_edit(turn_id, ko, base=base, steps=cards.steps, checks=checks)
        change_set = response.extras.change_set
        return response.model_copy(
            update={"reply_text": "\n".join([response.reply_text + ("\n" if cards.warnings else ""), *_check_lines((), cards.warnings, ko)]) + offers, "suggestions": answers, "extras": extras.model_copy(update={"change_set": change_set})}
        )

    async def _propose_edit(
        self,
        turn_id: str,
        ko: bool,
        *,
        base: WorkflowGraph,
        steps: Sequence[EditStep],
        checks: Sequence[RequestCheck],
    ) -> CopilotTurnResponse:
        operations: list[WorkflowPatchOp] = []
        graph = base
        for step in steps:
            ops = step.on(graph)
            operations += ops
            graph = apply_steps(graph, [step])
        diff = compute_workflow_diff(base, graph)
        deps = await self._store.list_workflow_schedule_deps(base.id)
        rec = await self._store.get_workflow_record(base.id)
        proposal = self._proposals.create(
            kind="workflow_patch",
            workflow_id=base.id,
            base_canvas_hash=diff.base_hash,
            base_saved_revision=rec[1] if rec is not None else None,
            candidate_graph=graph,
            candidate_hash=diff.candidate_hash,
            diff=diff,
            operations=operations,
        )
        change_set = self.change_sets.create(base, steps)
        count = len(change_set.changes)
        return CopilotTurnResponse(
            turn_id=turn_id,
            intent="edit_workflow",
            reply_text=(
                f"변경 {count}건을 제안했어요. 아직 적용하지 않았어요."
                if ko
                else f"Proposed {count} change(s). Nothing is applied yet."
            ),
            surfaces=_workflow_change_surface(
                f"workflow_diff_{turn_id}",
                ko,
                title="워크플로우 변경 미리보기" if ko else "Workflow change preview",
                name=graph.name,
                diff=diff,
                checks=checks,
                proposal=proposal,
                has_active_schedule=any(bool(d["enabled"]) for d in deps),
            ),
            proposal_id=proposal.proposal_id,
            proposal_signature=proposal.signature,
            candidate_graph=graph,
            diff=diff,
            extras=CopilotAgentExtras(change_set=change_set),
        )

    def _what_was_offered(self, message: CopilotStoredMessage, canvas: WorkflowGraph | None) -> str:
        """For the next turn's model: what a proposal held and what the user did with it."""
        offered = message.extras.change_set
        if offered is None:
            return ""
        applied = self.change_sets.applied_in(offered.change_set_id, canvas) if canvas is not None else None
        parts = [
            f"{c.title_ko} ({'적용됨' if applied and c.change_id in applied else '적용 안 됨'})" for c in offered.changes
        ]
        return f"[서버 기록: 제안한 변경: {'; '.join(parts)}] "

    async def _answer_state(
        self, turn_id: str, req: CopilotTurnRequest, stored: CopilotThreadDetail | None, ko: bool
    ) -> CopilotTurnResponse:
        """What was applied, saved, started and watched, from the records and never from a model."""
        lines: list[str] = []
        canvas = req.active_workflow
        if canvas is not None:
            raw = await self._store.get_workflow_record(canvas.id)
            saved = WorkflowGraph.model_validate_json(raw[0]) if raw is not None else None
            state = (
                ("아직 저장한 적이 없어요.", "was never saved.")
                if saved is None
                else ("저장된 그대로예요.", "is as it was saved.")
                if saved == canvas
                else ("저장하지 않은 변경이 있어요. 저장을 눌러야 남아요.", "has changes that are not saved.")
            )[0 if ko else 1]
            lines.append(f"`{canvas.name}`: {state}")
            offers = [m.extras.change_set for m in (stored.messages if stored else []) if m.extras.change_set]
            if offers:
                applied = self.change_sets.applied_in(offers[-1].change_set_id, canvas)
                for change in offers[-1].changes:
                    done = applied is not None and change.change_id in applied
                    label = ("적용됨" if done else "적용 안 됨") if ko else ("Applied" if done else "Not applied")
                    lines.append(f"**[{label}]** {change.title_ko if ko else change.title_en}")
            schedules = [d for d in await self._store.list_workflow_schedule_deps(canvas.id) if bool(d["enabled"])]
            names = ", ".join(str(d["name"]) for d in schedules)
            running = f"운용 중이에요 ({names})." if schedules else "운용하고 있지 않아요."
            running_en = f"It is running ({names})." if schedules else "It is not running."
            lines.append(running if ko else running_en)
        watches, trace = await self._tool_executor.execute("list_watches", {})
        if trace.ok:
            count = sum(1 for w in watches.get("watches", []) if w.get("status") == "active")
            lines.append(f"켜져 있는 감시는 {count}개예요." if ko else f"{count} alert(s) are on.")
        if not lines:
            lines.append("열려 있는 전략이 없어요." if ko else "No strategy is open.")
        heading = "**지금 상태** (서버 기록이에요)" if ko else "**The state now** (from the server's records)"
        return CopilotTurnResponse(
            turn_id=turn_id, intent="general_help",
            reply_text=f"{heading}\n" + "\n".join(f"- {line}" for line in lines),
        )  # fmt: skip

    async def _answer_shares(
        self, turn_id: str, req: CopilotTurnRequest, question: SharesQuestion, ko: bool
    ) -> CopilotTurnResponse:
        """How many shares are guarded and why nothing was sold, from the records and never from a model."""
        payload, trace = await self._tool_executor.execute("get_strategy_shares", {})
        if not trace.ok:
            text = (
                "전략의 주식 기록을 지금 읽지 못했어요. 잠시 뒤 다시 물어보세요."
                if ko
                else "The share records could not be read. Ask again shortly."
            )
        else:
            named = ShareReport.model_validate(payload["report"]).about(req.message, req.active_workflow.id if req.active_workflow else None)
            text = {"guarded": guarded_answer, "protect": protect_answer, "not_sold": why_not_sold}[question](named, ko=ko)
        return CopilotTurnResponse(
            turn_id=turn_id, intent="general_help", reply_text=text, tool_calls=[trace],
            suggestions=(
                ["내 주식 몇 주를 지켜 줘?" if question == "not_sold" else "왜 안 팔았어?"]
                if ko
                else ["How many shares are guarded?" if question == "not_sold" else "Why was nothing sold?"]
            ),
        )  # fmt: skip

    async def _handle_delete_workflow(
        self, turn_id: str, req: CopilotTurnRequest, ko: bool
    ) -> CopilotTurnResponse:
        saved = await self._saved_workflows()
        open_id = req.active_workflow.id if req.active_workflow is not None else None
        target = find_workflow_to_delete(req.message, saved, open_id)
        if target is not None:
            return await self._propose_delete(turn_id, ko, target)
        names = [w.name for w in saved]
        listed = "\n".join(f"- {w.name} (`{w.id}`)" for w in saved[:10])
        return CopilotTurnResponse(
            turn_id=turn_id,
            intent="delete_workflow",
            reply_text=(
                (
                    f"### 어떤 전략을 삭제할까요?\n\n{listed}\n\n- 전략 이름을 넣어 다시 말씀해 주세요."
                    if ko
                    else f"### Which workflow should be deleted?\n\n{listed}\n\n- Ask again with its name."
                )
                if saved
                else "저장된 전략이 아직 없어요."
                if ko
                else "There are no saved workflows to delete."
            ),
            suggestions=[
                f"{label} 전략 삭제해줘" if ko else f"Delete the {label} strategy"
                for w in saved[:5]
                for label in [w.name if names.count(w.name) == 1 else w.id]
            ],
        )

    async def _propose_delete(
        self, turn_id: str, ko: bool, target: WorkflowGraph
    ) -> CopilotTurnResponse:
        deps = await self._store.list_workflow_schedule_deps(target.id)
        active_scheds = [str(d["name"]) for d in deps if bool(d["enabled"])]
        has_active = bool(active_scheds)

        proposal = self._proposals.create(
            kind="workflow_delete",
            workflow_id=target.id,
            base_canvas_hash=full_document_hash(target),
        )

        surface_id = f"delete_confirm_{turn_id}"
        components = [
            A2UIComponentNode(
                id="root",
                component="ConfirmDangerCard",
                props={
                    "title": "워크플로우 삭제 확인" if ko else "Confirm workflow deletion",
                    "targetId": {"@path": "/view/targetId"},
                    "targetName": {"@path": "/view/targetName"},
                    "warning": {"@path": "/view/warning"},
                    "blocked": {"@path": "/view/blocked"},
                    "confirmLabel": "영구 삭제 확인" if ko else "Confirm delete",
                    "cancelLabel": "취소" if ko else "Cancel",
                    "proposalId": {"@path": "/view/proposalId"},
                    "proposalSignature": {"@path": "/view/proposalSignature"},
                },
            )
        ]
        warning = (
            f"실행 중인 스케줄({', '.join(active_scheds)})이 이 전략을 사용 중이라 삭제할 수 없어요. 먼저 스케줄을 일시중지하거나 삭제해 주세요."
            if has_active and ko
            else f"Blocked: active schedule(s) ({', '.join(active_scheds)}) depend on this workflow. Pause or delete them first."
            if has_active
            else f"'{target.name}' ({target.id}) 전략을 삭제합니다. 이 작업은 되돌릴 수 없어요."
            if ko
            else f"This permanently deletes '{target.name}' ({target.id})."
        )
        return CopilotTurnResponse(
            turn_id=turn_id,
            intent="delete_workflow",
            reply_text=(
                f"### `{target.name}` 삭제 전 안전 점검 완료\n\n"
                "- 실행 중인 스케줄 의존성을 확인했어요. 삭제는 전략 목록에서 직접 하세요."
                if ko
                else f"### Dependency check complete for `{target.name}`\n\n"
                "- Delete it from the strategies list."
            ),
            surfaces=_surface_bundle(
                surface_id,
                components,
                {
                    "view": {
                        "targetId": target.id,
                        "targetName": target.name,
                        "warning": warning,
                        "blocked": has_active,
                        "proposalId": proposal.proposal_id,
                        "proposalSignature": proposal.signature,
                    }
                },
            ),
            proposal_id=proposal.proposal_id,
            proposal_signature=proposal.signature,
            delete_target_id=target.id,
        )

    async def _handle_prepare_order(
        self,
        turn_id: str,
        req: CopilotTurnRequest,
        ko: bool,
        llm_used: bool,
        model_used: str | None,
    ) -> CopilotTurnResponse:
        # An order draft is only for a stock that the user named or has open.
        reading = read_or_none(req.active_workflow) if req.active_workflow is not None else None
        fallback = req.active_symbol or (reading.symbol.canonical if reading is not None else None)
        if fallback is None and _symbol_in_text(req.message) is None:
            return CopilotTurnResponse(
                turn_id=turn_id,
                intent="prepare_order",
                reply_text="어느 종목을 주문할지 말하지 않았어요. 종목 이름을 넣어 다시 말해 주세요." if ko else "Which stock? Say it again with its name.",
                suggestions=[],
            )
        sym, display_name = _detect_symbol_from_text(req.message, fallback)
        side: Literal["buy", "sell"] = "sell" if any(k in req.message for k in ("팔", "매도", "sell")) else "buy"
        budget = _extract_budget(req.message)
        currency: Literal["KRW", "USD"] = "KRW" if sym.exchange == Exchange.KRX else "USD"

        quote: Quote | None = None
        if self._quote_lookup is not None:
            try:
                quote = await self._quote_lookup(sym)
            except Exception:
                quote = None

        limit_price = str(quote.last_price) if quote is not None and quote.last_price > 0 else ""
        shares = _extract_share_count(req.message)
        qty = str(shares) if shares is not None else "1"
        market = sym.exchange == Exchange.KRX and any(
            k in req.message.lower() for k in ("시장가", "market order")
        )
        est_total = ""
        if quote is not None and quote.last_price > 0:
            if shares is None and budget is not None and budget[1] == currency:
                raw_shares = (budget[0] / quote.last_price).to_integral_value(rounding=ROUND_DOWN)
                qty = str(max(1, int(raw_shares)))
            est_val = Decimal(qty) * quote.last_price
            est_total = (
                f"{int(est_val):,}원"
                if currency == "KRW"
                else f"${est_val.quantize(Decimal('0.01')):,.2f}"
            )

        draft = OrderDraftPayload(
            exchange=sym.exchange,
            ticker=sym.ticker,
            name=display_name,
            side=side,
            order_kind="market" if market else "limit",
            quantity=qty,
            limit_price=limit_price,
            currency=currency,
            estimated_total=est_total,
            quote_as_of_utc=quote.as_of_utc.isoformat() if quote is not None else None,
        )

        surface_id = f"order_draft_{turn_id}"
        components = [
            A2UIComponentNode(
                id="root",
                component="OrderDraftCard",
                props={
                    "title": "수동 주문 초안 (아직 제출 안 됨)" if ko else "Manual order draft (not submitted)",
                    "symbolLabel": {"@path": "/view/symbolLabel"},
                    "side": {"@path": "/view/side"},
                    "quantity": {"@path": "/view/quantity"},
                    "limitPrice": {"@path": "/view/limitPrice"},
                    "estimatedTotal": {"@path": "/view/estimatedTotal"},
                    "fillLabel": "주문서에 채우기" if ko else "Fill order form",
                },
            )
        ]
        return CopilotTurnResponse(
            turn_id=turn_id,
            intent="prepare_order",
            reply_text=(
                f"### {display_name} (`{sym.canonical}`) 수동 주문 초안\n\n"
                "- **주문서에 채우기**를 누르면 주문서에 값만 채워집니다.\n"
                "- 최종 제출은 가격·수량을 직접 확인한 뒤 진행돼요."
                if ko
                else f"### Manual order draft for `{sym.canonical}`\n\n"
                "- Clicking **Fill order form** populates the form without submitting."
            ),
            surfaces=_surface_bundle(
                surface_id,
                components,
                {
                    "view": {
                        "symbolLabel": f"{display_name} · {sym.canonical}",
                        "side": side,
                        "quantity": qty,
                        "limitPrice": limit_price or ("현재가 조회 불가 (직접 입력)" if ko else "Quote unavailable"),
                        "estimatedTotal": est_total or "—",
                    }
                },
            ),
            order_draft=draft,
            llm_used=llm_used,
            model_used=model_used,
        )

    async def _handle_diagnose_rejections(
        self,
        turn_id: str,
        req: CopilotTurnRequest,
        ko: bool,
        llm_used: bool,
        model_used: str | None,
    ) -> CopilotTurnResponse:
        # The order behind the chip, or the latest rejections when the question names none.
        order_key = req.selection.id if req.selection and req.selection.kind == "order" else None
        receipts = await self._store.list_receipts(
            order_idempotency_key=order_key,
            outcomes=(
                DecisionOutcome.RISK_REJECTED,
                DecisionOutcome.BROKER_REJECTED,
                DecisionOutcome.BLOCKED_KILL_SWITCH,
                DecisionOutcome.SLEEP_MODE_BLOCKED,
            ),
            limit=5,
        )
        reasons = [describe_rejection(item, ko=ko) for item in receipts]
        if not reasons and order_key is not None:
            reasons = [
                "이 주문에는 거절 판단 기록이 없어요. 주문 목록의 사유 칸을 확인하세요."
                if ko
                else "This order has no rejection record. See the reason column of the order list."
            ]
        elif not reasons:
            reasons = [
                "최근 거절된 주문 기록이 없어요. 지금 한도는 설정 > 위험 한도에서 볼 수 있어요."
                if ko
                else "No recent rejected decision receipts found."
            ]
        surface_id = f"diag_{turn_id}"
        components = [
            A2UIComponentNode(
                id="root",
                component="DiagnosticsCard",
                props={
                    "title": "주문이 거절된 이유" if ko else "Why the order was rejected",
                    "severity": "warning" if receipts else "info",
                    "reasons": {"@path": "/view/reasons"},
                },
            )
        ]
        return CopilotTurnResponse(
            turn_id=turn_id,
            intent="diagnose_rejections",
            reply_text=(
                ("판단 기록에서 거절 이유를 찾았어요." if receipts else "거절된 기록을 찾지 못했어요.")
                if ko
                else "These reasons come from the decision records."
                if receipts
                else "There is no record of a rejection."
            ),
            surfaces=_surface_bundle(surface_id, components, {"view": {"reasons": reasons}}),
            suggestions=(
                ["삼성전자 100만원 안에서 지정가로 살 준비해줘", "비중을 15%로 바꿔줘"]
                if ko
                else ["Prepare a Samsung limit buy within 1M KRW", "Set allocation to 15%"]
            ),
            llm_used=llm_used,
            model_used=model_used,
        )

    def _handle_explain_workflow(
        self,
        turn_id: str,
        req: CopilotTurnRequest,
        ko: bool,
        llm_used: bool,
        model_used: str | None,
    ) -> CopilotTurnResponse:
        wf = req.active_workflow
        if wf is None:
            return CopilotTurnResponse(
                turn_id=turn_id,
                intent="explain_workflow",
                reply_text=(
                    "### 설명할 전략이 열려 있지 않아요\n\n- **전략** 화면에서 전략을 연 뒤 다시 물어보세요."
                    if ko
                    else "### No active workflow to explain\n\n- Open a strategy in **Strategies** first."
                ),
                llm_used=llm_used,
                model_used=model_used,
            )
        lines = "\n".join(f"- {line}" for line in rule_sentences(wf, ko=ko))
        return CopilotTurnResponse(
            turn_id=turn_id,
            intent="explain_workflow",
            reply_text=(
                f"### `{wf.name}`이 하는 일\n\n{lines}\n\n> 전략에서 직접 읽은 내용이에요."
                if ko
                else f"### What `{wf.name}` does\n\n{lines}\n\n> Read from the strategy itself."
            ),
            suggestions=(
                ["손절 7% 추가해줘", "비중을 15%로 바꿔줘"]
                if ko
                else ["Add a 7% stop loss", "Set allocation to 15%"]
            ),
            model_used=model_used,
        )

    async def _handle_general_help(
        self,
        turn_id: str,
        req: CopilotTurnRequest,
        ko: bool,
        llm_used: bool,
        model_used: str | None,
        turn: TurnState,
    ) -> CopilotTurnResponse:
        suggestions = (
            [
                "여기에 RSI 35 이하 조건 추가하고 손절 -5% 가드 붙여줘",
                "지금 이 전략 쉽게 설명해줘",
                "비중을 15%로 바꿔줘",
            ]
            if req.active_workflow is not None and ko
            else [
                "엔비디아 200만원어치 RSI 과매도 전략 만들어줘",
                "삼성전자 지금 얼마야? 100만원 안에서 지정가로 살 준비해줘",
                "내 전략 왜 자꾸 거절돼?",
            ]
            if ko
            else [
                "Build an NVDA RSI oversold strategy",
                "Check Samsung quote and prepare a limit buy within 1M KRW",
                "Why was my order rejected?",
            ]
        )

        # Run the multi-step Skills + Tools ReAct Agent loop when an LLM provider is connected!
        context_bits: list[str] = [f"page={req.page}"]
        if req.active_symbol:
            context_bits.append(f"active_symbol={req.active_symbol}")
        if req.selection is not None:
            context_bits.append(
                f"selected {req.selection.kind}={req.selection.id} {req.selection.label}".strip()
            )
        if req.active_workflow is not None:
            context_bits.append(
                f"active_workflow={req.active_workflow.name}. Its rule, read by the server: "
                + " ".join(rule_sentences(req.active_workflow, ko=ko))
            )
        agent_result = await run_copilot_agent(
            llm=self._llm,
            executor=self._tool_executor,
            message=req.message,
            page=req.page,
            ko=ko,
            model=req.model,
            history=[{"role": h.role, "text": h.text[:600]} for h in req.history[-6:]],
            context_summary=" | ".join(context_bits),
            has_active_workflow=req.active_workflow is not None,
            turn=turn,
        )
        if agent_result is None:
            # The reply below did not come from the run that planned these.
            turn.staged.clear()
        if agent_result is not None and agent_result.markdown:
            eff_model = model_used or self._resolve_model_used(req.model, llm_used=True)
            return CopilotTurnResponse(
                turn_id=turn_id,
                intent="general_help",
                reply_text=self._checked_answer(agent_result.markdown, req, ko=ko),
                # A suggestion becomes the user's own message on a click, so web text must not write it.
                suggestions=[] if turn.has_web_text else agent_result.suggestions or suggestions,
                tool_calls=agent_result.tool_calls,
                skills_used=agent_result.skills_used,
                llm_used=True,
                model_used=eff_model,
            )

        # Fallback: direct conversational Markdown reply if JSON agent loop didn't respond
        llm_reply = await self._try_llm_chat_reply(req, ko=ko)
        if llm_reply:
            eff_model = model_used or self._resolve_model_used(req.model, llm_used=True)
            llm_reply = self._checked_answer(llm_reply, req, ko=ko)
            return CopilotTurnResponse(
                turn_id=turn_id,
                intent="general_help",
                reply_text=llm_reply,
                suggestions=suggestions,
                llm_used=True,
                model_used=eff_model,
            )

        if ko and _asks_for_limits(req.message.lower()):
            limits, trace = await self._tool_executor.execute("get_risk_limits", {}, turn=turn)
            if trace.ok:
                return CopilotTurnResponse(
                    turn_id=turn_id,
                    intent="general_help",
                    reply_text="### 지금 적용 중인 위험 한도\n\n" + "\n\n".join(fact_tables(limits["facts_ko"])),
                    suggestions=suggestions,
                    tool_calls=[trace],
                )

        fallback_md = (
            "### 안녕하세요! SignalLoom AI 도우미예요\n\n"
            "아래 작업을 대화로 요청하시면 **입력·미리보기 카드**로 안전하게 도와드려요.\n\n"
            "- **전략 초안 만들기**: `엔비디아 200만원어치 RSI 과매도 전략 만들어줘`\n"
            "- **워크플로우 편집**: `여기에 손절 -5% 가드 붙여줘`, `비중을 15%로 바꿔줘`\n"
            "- **시세 · 주문 준비**: `삼성전자 지금 얼마야? 100만원 안에서 지정가로 살 준비해줘`\n"
            "- **거절 원인 분석**: `내 전략 왜 자꾸 거절돼?`\n\n"
            "> 아래 추천 버튼을 눌러 바로 시작해 보세요."
            if ko
            else "### Hi! I'm SignalLoom AI\n\n"
            "Ask in plain language and I'll build **interactive preview cards** before anything changes:\n\n"
            "- **Draft a strategy**: `Build an NVDA RSI oversold strategy`\n"
            "- **Edit workflow**: `Add a -5% stop loss guard`, `Set allocation to 15%`\n"
            "- **Quote & order draft**: `Check Samsung quote and prepare a limit buy within 1M KRW`\n"
            "- **Diagnostics**: `Why was my order rejected?`"
        )
        return CopilotTurnResponse(
            turn_id=turn_id,
            intent="general_help",
            reply_text=fallback_md,
            suggestions=suggestions,
            llm_used=llm_used,
            model_used=model_used,
        )

    async def handle_action(self, req: CopilotActionRequest) -> CopilotActionResponse:
        response = await self._dispatch_action(req)
        tid = (req.thread_id or "").strip() or None
        if tid is not None:
            await self._store.upsert_copilot_thread(tid, title=req.action.name)
            await self._store.append_copilot_message(
                thread_id=tid,
                message_id=f"act-{uuid.uuid4().hex[:12]}",
                role="assistant",
                text=response.reply_text,
                intent=req.action.name,
                surfaces_json=json.dumps(
                    [env.model_dump(mode="json", exclude_none=True) for env in response.surfaces],
                    ensure_ascii=False,
                ),
            )
            return response.model_copy(update={"thread_id": tid})
        return response

    async def _form_graph(self, ctx: dict[str, Any]) -> WorkflowGraph:
        """The strategy the card showed, or the same sentence read again after it expired."""
        proposal_id = str(ctx.get("proposalId") or "")
        record = self._proposals.get(proposal_id)
        if record is not None and record.candidate_graph and self._proposals.is_active(proposal_id):
            return record.candidate_graph
        prompt = str(ctx.get("prompt") or "")
        if not prompt.strip():
            raise WorkflowValidationError(["The strategy form has no sentence to build from."])
        compiled = compile_sentence(prompt[:1000])
        if compiled.graph is None or compiled.understanding is None:
            raise WorkflowValidationError(["Could not compile strategy parameters into a workflow."])
        refused = check_create_request(compiled.understanding)
        if refused is not None:
            raise WorkflowValidationError([f"Not understood: {refused.clause}"])
        return compiled.graph

    async def _dispatch_action(self, req: CopilotActionRequest) -> CopilotActionResponse:
        action = req.action
        ko = req.locale == "ko"
        ctx = action.context

        if action.name == "preview_strategy_form":
            threshold = str(ctx.get("threshold") or "").strip()
            fraction = str(ctx.get("equityFraction") or "").strip()
            raw_policy = str(ctx.get("executionPolicy") or "APPROVAL_REQUIRED")
            # Never allow AUTO escalation via form action
            policy = (
                ExecutionPolicy.DRY_RUN
                if raw_policy == "DRY_RUN"
                else ExecutionPolicy.APPROVAL_REQUIRED
            )
            graph = (await self._form_graph(ctx)).model_copy(update={"execution_policy": policy})
            # Change only the setting the field is about: a share of equity, and the entry RSI.
            nodes = graph.node_map()
            patch_ops: list[WorkflowPatchOp] = []
            sizer = next((n for n in graph.nodes if n.type == "position_sizer"), None)
            if fraction and sizer is not None and sizer.config.get("sizing_mode") == "percent_of_equity":
                patch_ops.append(
                    UpdateNodeConfigOp(node_id=sizer.id, changes={"equity_fraction": fraction})
                )
            for node in graph.nodes if threshold else ():
                source = nodes.get(str(node.config.get("left_node_id")))
                if (
                    node.id.startswith(NODE_ENTRY_COND_PREFIX)
                    and source is not None
                    and source.config.get("indicator") == "rsi"
                ):
                    patch_ops.append(
                        UpdateNodeConfigOp(node_id=node.id, changes={"threshold": threshold})
                    )
                    break
            if patch_ops:
                preview = apply_workflow_patch(graph, patch_ops, allow_policy_escalation=False)
                graph = preview.candidate
            return CopilotActionResponse(
                ok=True,
                action_name=action.name,
                reply_text=(
                    f"고른 값({word_for(policy.value, ko=ko)})을 전략 초안에 반영했어요. 저장·실행은 직접 확인 후 진행해 주세요."
                    if ko
                    else "Applied your confirmed parameters to the draft."
                ),
                surfaces=[A2UIEnvelope(deleteSurface=DeleteSurfaceBody(surfaceId=action.surfaceId))],
                applied_graph=graph,
            )

        if action.name == "apply_proposal":
            pid = str(ctx.get("proposalId") or "")
            sig = str(ctx.get("proposalSignature") or "")
            cur_hash = (
                full_document_hash(req.active_workflow)
                if req.active_workflow is not None
                else None
            )
            consumed = self._proposals.consume(
                proposal_id=pid,
                signature=sig,
                current_canvas_hash=cur_hash,
            )
            if consumed.candidate_graph is None:
                raise WorkflowValidationError(["Proposal has no candidate graph to apply."])
            return CopilotActionResponse(
                ok=True,
                action_name=action.name,
                reply_text=(
                    "검증된 변경안을 캔버스 초안에 적용했어요. [되돌리기]로 언제든 복원할 수 있고, 영구 반영은 [저장]을 눌러 주세요."
                    if ko
                    else "Applied validated proposal to canvas draft. Use Undo anytime, or Save when ready."
                ),
                surfaces=[A2UIEnvelope(deleteSurface=DeleteSurfaceBody(surfaceId=action.surfaceId))],
                applied_graph=consumed.candidate_graph,
                diff=consumed.diff,
            )

        if action.name == "confirm_delete_workflow":
            pid = str(ctx.get("proposalId") or "")
            sig = str(ctx.get("proposalSignature") or "")
            consumed = self._proposals.consume(proposal_id=pid, signature=sig)
            if consumed.kind != "workflow_delete":
                raise WorkflowValidationError(["Proposal is not a workflow deletion proposal."])
            try:
                deleted = await self._store.delete_workflow(consumed.workflow_id)
            except WorkflowDependencyConflictError:
                raise
            if not deleted:
                raise WorkflowValidationError([f"Workflow {consumed.workflow_id!r} was already deleted."])
            return CopilotActionResponse(
                ok=True,
                action_name=action.name,
                reply_text=(
                    "전략을 삭제했어요." if ko else "The strategy was deleted."
                ),
                surfaces=[A2UIEnvelope(deleteSurface=DeleteSurfaceBody(surfaceId=action.surfaceId))],
                deleted_workflow_id=consumed.workflow_id,
            )

        if action.name == "discard_proposal":
            pid = str(ctx.get("proposalId") or "")
            if pid:
                self._proposals.discard(pid)
            return CopilotActionResponse(
                ok=True,
                action_name=action.name,
                reply_text=("제안을 취소했어요. 기존 전략은 그대로 유지됩니다." if ko else "Proposal discarded."),
                surfaces=[A2UIEnvelope(deleteSurface=DeleteSurfaceBody(surfaceId=action.surfaceId))],
            )

        raise WorkflowValidationError([f"Unsupported A2UI action: {action.name!r}"])
