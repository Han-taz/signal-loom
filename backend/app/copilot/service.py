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
import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable, Sequence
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
from app.copilot.agent import run_copilot_agent
from app.copilot.proposals import ProposalRecord, WorkflowPatchProposalStore
from app.copilot.rejection_reasons import describe_rejection
from app.copilot.rule_edits import (
    RuleEditPlan,
    RuleRefusal,
    asks_to_delete_workflow,
    check_create_request,
    find_workflow_to_delete,
    plan_rule_edits,
)
from app.copilot.skills import SKILL_CATALOG, CopilotSkillSpec
from app.copilot.tools import (
    TOOL_DEF_BY_NAME,
    TOOL_DEFINITIONS,
    CopilotDataPorts,
    CopilotToolExecutor,
    ToolCallTrace,
    ToolDefinition,
)
from app.copilot.workflow_agent import (
    WORKFLOW_TOOL_DEFINITIONS,
    RequestOutcome,
    WorkflowAgentResult,
    run_workflow_agent,
)
from app.db.store import StateStore
from app.domain.errors import WorkflowDependencyConflictError, WorkflowValidationError
from app.domain.models import Exchange, Quote, Symbol
from app.domain.receipts import DecisionOutcome
from app.market.symbols import catalog_names, search_symbol_catalog_page
from app.workflow.dna_parser import StrategyDnaCompileRequest, StrategyDNAService
from app.workflow.llm import LLMClient
from app.workflow.models import ExecutionPolicy, WorkflowGraph
from app.workflow.patch_ops import (
    UpdateNodeConfigOp,
    WorkflowGraphDiff,
    WorkflowPatchOp,
    apply_workflow_patch,
    describe_new_workflow,
)
from app.workflow.semantic_validator import full_document_hash

logger = logging.getLogger(__name__)

CopilotPage = Literal["/", "/studio", "/gurus", "/settings"]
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
    if fallback_canonical and ":" in fallback_canonical:
        ex, tk = fallback_canonical.split(":", 1)
        try:
            sym = Symbol(exchange=Exchange(ex.strip().upper()), ticker=tk.strip().upper())
            return (sym, sym.ticker)
        except Exception:
            pass
    return (Symbol(exchange=Exchange.KRX, ticker="005930"), "삼성전자")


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


def _classify_intent_deterministic(message: str, has_workflow: bool) -> CopilotIntentKind:
    lower = message.lower()
    if any(k in lower for k in ("왜 거절", "거절", "rejected", "risk", "한도", "왜 안", "실패 이유")):
        return "diagnose_rejections"
    if asks_to_delete_workflow(message):
        return "delete_workflow"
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


def _suggest_model_note(ko: bool) -> str:
    return (
        "> 지금은 연결된 AI 모델이 없어 정해진 문장만 처리할 수 있어요. 설정에서 모델을 연결하면 자유롭게 요청할 수 있어요."
        if ko
        else "> No AI model is connected, so only fixed phrases work. Connect one in Settings for free-form requests."
    )


def _request_lines(requests: Sequence[RequestOutcome], ko: bool) -> list[str]:
    done, missed = ("완료", "안 됨") if ko else ("Done", "Not done")
    return [
        f"- **[{done if r.status == 'done' else missed}]** {r.request}"
        + (f" ({r.detail})" if r.detail else "")
        for r in requests
    ]


def _proposal_reply(
    heading: str, note: str, requests: Sequence[RequestOutcome], ko: bool
) -> str:
    guide = (
        "> 아래 카드에서 실제 변경 내용을 확인하고 **캔버스에 적용**을 눌러 주세요. 적용 후에도 되돌릴 수 있어요."
        if ko
        else "> Check the actual changes on the card below, then click **Apply to canvas**. You can undo it."
    )
    parts = (heading, note, "\n".join(_request_lines(requests, ko)), guide)
    return "\n\n".join(part for part in parts if part)


def _workflow_change_surface(
    surface_id: str,
    ko: bool,
    *,
    title: str,
    name: str,
    diff: WorkflowGraphDiff,
    requests: Sequence[RequestOutcome],
    proposal: ProposalRecord,
    has_active_schedule: bool,
    reported_by_model: bool,
) -> list[A2UIEnvelope]:
    view = {
        "workflowName": name,
        "changes": diff.summary_ko if ko else diff.summary_en,
        "requests": [
            {"text": r.request, "done": r.status == "done", "detail": r.detail} for r in requests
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
                ("요청별 처리 결과 (AI 보고)" if ko else "Result per request (reported by AI)")
                if reported_by_model
                else ("요청별 처리 결과" if ko else "Result per request")
            ),
            "applyLabel": "캔버스에 적용" if ko else "Apply to canvas",
            "discardLabel": "취소" if ko else "Discard",
        },
    )
    return _surface_bundle(surface_id, [card], {"view": view})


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
        self._llm = llm
        self._quote_lookup = quote_lookup or (ports.get_quote if ports is not None else None)
        effective_ports = (
            ports
            if ports is not None
            else CopilotDataPorts(get_quote=quote_lookup)
        )
        self._tool_executor = CopilotToolExecutor(store=store, ports=effective_ports)

    def get_capabilities(self) -> CopilotCapabilitiesResponse:
        return CopilotCapabilitiesResponse(
            skills=list(SKILL_CATALOG),
            tools=[*TOOL_DEFINITIONS, *WORKFLOW_TOOL_DEFINITIONS],
        )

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
            "account/portfolio questions, guru 13F/market radar queries, and open-ended research "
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
            "`inline code` for tickers/indicators (e.g. `RSI`, `NVDA`, `KRX:005930`), and compact Markdown tables for comparisons.\n"
            "- Keep replies concise (typically 3-10 lines, never a dense single-paragraph wall of text).\n"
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

    async def delete_thread(self, thread_id: str) -> bool:
        return await self._store.delete_copilot_thread(thread_id)

    async def handle_turn(self, req: CopilotTurnRequest) -> CopilotTurnResponse:
        turn_id = f"turn-{uuid.uuid4().hex[:12]}"
        thread_id = (req.thread_id or "").strip() or f"thr-{uuid.uuid4().hex[:12]}"
        ko = req.locale == "ko"

        # Hydrate recent conversation turns from SQLite if client didn't supply history
        effective_req = req
        if not req.history and req.thread_id:
            stored = await self.get_thread(thread_id)
            if stored is not None and stored.messages:
                hydrated = [
                    CopilotHistoryTurn(role=m.role, text=m.text[:1500])
                    for m in stored.messages[-6:]
                    if m.text.strip()
                ]
                if hydrated:
                    effective_req = req.model_copy(update={"history": hydrated})

        det_intent = _classify_intent_deterministic(
            effective_req.message, effective_req.active_workflow is not None
        )
        rule_plan = (
            plan_rule_edits(
                effective_req.active_workflow, effective_req.message, effective_req.selected_node_id
            )
            if effective_req.active_workflow is not None
            else None
        )
        if isinstance(rule_plan, RuleEditPlan):
            det_intent = "edit_workflow"
        llm_hint = await self._try_llm_intent(effective_req)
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
                intent = det_intent if keeps_keyword_match else raw_i

        model_used = self._resolve_model_used(effective_req.model, llm_used=llm_used)

        workflow_reply = (
            await self._handle_workflow_with_model(turn_id, effective_req, ko, intent)
            if intent in _WORKFLOW_INTENTS
            else None
        )
        if workflow_reply is None and intent in _WORKFLOW_INTENTS:
            # No model answered: the keyword reading decides, and rules do all or nothing.
            intent = det_intent if det_intent in _WORKFLOW_INTENTS else intent

        if workflow_reply is not None:
            response = workflow_reply
        elif intent == "create_strategy":
            response = await self._handle_create_strategy(
                turn_id, effective_req, ko, llm_used, model_used
            )
        elif intent == "edit_workflow":
            response = await self._handle_edit_workflow(turn_id, effective_req, ko, rule_plan)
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
                turn_id, effective_req, ko, llm_used, model_used
            )

        # Shielded so a stopped turn is saved as a whole or not at all.
        await asyncio.shield(self._persist_turn(turn_id, thread_id, effective_req, response))
        return response.model_copy(update={"thread_id": thread_id})

    async def _persist_turn(
        self,
        turn_id: str,
        thread_id: str,
        req: CopilotTurnRequest,
        response: CopilotTurnResponse,
    ) -> None:
        """Persist the thread with its user and assistant messages in SQLite."""
        await self._store.upsert_copilot_thread(
            thread_id,
            title=req.message,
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
        )

    async def _handle_create_strategy(
        self,
        turn_id: str,
        req: CopilotTurnRequest,
        ko: bool,
        llm_used: bool,
        model_used: str | None,
    ) -> CopilotTurnResponse:
        dna_service = StrategyDNAService(llm=self._llm)
        compiled = await dna_service.compile(
            StrategyDnaCompileRequest(prompt=req.message, model=req.model)
        )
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
                llm_used=llm_used,
                model_used=model_used,
            )
        if compiled.source == "rule_fallback":
            refused = check_create_request(req.message, catalog_names(compiled.spec.symbol))
            if refused is not None:
                return self._refusal(
                    turn_id,
                    "create_strategy",
                    ko,
                    clause=refused.clause,
                    reason_ko=refused.reason_ko,
                    reason_en=refused.reason_en,
                )
        budget_info = _extract_budget(req.message)
        spec = compiled.spec
        sym = spec.symbol
        graph = compiled.graph
        # Ensure conversational strategy creation NEVER starts on AUTO
        if graph.execution_policy == ExecutionPolicy.AUTO:
            graph = graph.model_copy(update={"execution_policy": ExecutionPolicy.APPROVAL_REQUIRED})

        # Extract editable initial form defaults
        rsi_val = "30"
        for cond in spec.entry.conditions:
            if cond.indicator == "rsi" and cond.threshold is not None:
                rsi_val = str(cond.threshold)
        alloc_frac = str(spec.sizing.equity_fraction or Decimal("0.15"))
        surface_id = f"strategy_form_{turn_id}"

        budget_note_ko = ""
        budget_note_en = ""
        if budget_info is not None:
            amt, ccy = budget_info
            formatted_amt = f"{int(amt):,}원" if ccy == "KRW" else f"${amt:,.2f}"
            budget_note_ko = (
                f"말씀하신 금액({formatted_amt})은 현재 비중 기반 규칙으로 자동 변환하지 않고 "
                f"아래 비중 슬라이더({int(Decimal(alloc_frac) * 100)}%)로 확인받도록 띄웠어요."
            )
            budget_note_en = (
                f"Your requested budget ({formatted_amt}) was not silently converted; "
                f"confirm the equity allocation ({int(Decimal(alloc_frac) * 100)}%) below."
            )

        components = [
            A2UIComponentNode(
                id="root",
                component="Card",
                children=["title", "note", "symbol", "rsi", "alloc", "policy", "actions"],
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
                    "label": "진입 기준값 (RSI 등)" if ko else "Entry threshold (e.g. RSI)",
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
                    "primaryLabel": "이 조건으로 스튜디오에 초안 만들기" if ko else "Create Studio draft",
                    "actionName": "preview_strategy_form",
                    "contextBindings": {
                        "prompt": {"@path": "/view/originalPrompt"},
                        "exchange": {"@path": "/form/exchange"},
                        "ticker": {"@path": "/form/ticker"},
                        "threshold": {"@path": "/form/threshold"},
                        "equityFraction": {"@path": "/form/equityFraction"},
                        "executionPolicy": {"@path": "/form/executionPolicy"},
                    },
                },
            ),
        ]

        data_model: dict[str, Any] = {
            "view": {
                "headline": compiled.summary_ko if ko else f"{sym.canonical} strategy draft",
                "assumptionNote": (
                    (budget_note_ko if ko else budget_note_en)
                    or (
                        "아래 값을 바로 조정한 뒤 버튼을 누르면 스튜디오 초안에 반영됩니다. 아직 주문은 나가지 않아요."
                        if ko
                        else "Adjust values below and click to load the Studio draft. No orders are submitted."
                    )
                ),
                "symbolLabel": f"{spec.name} ({sym.canonical})",
                "originalPrompt": req.message,
            },
            "form": {
                "exchange": sym.exchange.value,
                "ticker": sym.ticker,
                "threshold": rsi_val,
                "equityFraction": alloc_frac,
                "executionPolicy": graph.execution_policy.value,
            },
        }

        proposal = self._proposals.create(
            kind="workflow_create",
            workflow_id=graph.id,
            base_canvas_hash="",
            candidate_graph=graph,
            candidate_hash=full_document_hash(graph),
        )
        return CopilotTurnResponse(
            turn_id=turn_id,
            intent="create_strategy",
            reply_text=(
                f"### {spec.name} (`{sym.canonical}`) 전략 초안 준비 완료\n\n"
                f"{compiled.summary_ko}\n\n"
                "- 아래 입력 카드에서 **진입 기준값 · 비중 · 주문 방식**을 직접 조정한 뒤 스튜디오에 반영해 주세요."
                if ko
                else f"### Strategy draft ready for `{sym.canonical}`\n\n"
                "- Adjust **threshold, allocation, and execution policy** in the card below before loading into Studio."
            ),
            surfaces=_surface_bundle(surface_id, components, data_model),
            suggestions=(
                ["여기에 손절 -5% 가드 붙여줘", "비중을 15%로 바꿔줘"]
                if ko
                else ["Add a -5% stop loss guard", "Set allocation to 15%"]
            ),
            proposal_id=proposal.proposal_id,
            proposal_signature=proposal.signature,
            candidate_graph=graph,
            llm_used=llm_used,
            model_used=model_used,
        )

    def _refusal(
        self,
        turn_id: str,
        intent: CopilotIntentKind,
        ko: bool,
        *,
        clause: str,
        reason_ko: str,
        reason_en: str,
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
                f"- **걸린 부분**: {clause}\n- **이유**: {reason_ko}\n\n{_suggest_model_note(ko)}"
                if ko
                else "### I did not understand all of that, so nothing was changed\n\n"
                f"- **Stopped at**: {clause}\n- **Reason**: {reason_en}\n\n{_suggest_model_note(ko)}"
            ),
            suggestions=examples if intent == "edit_workflow" else [],
        )

    async def _saved_workflows(self) -> list[WorkflowGraph]:
        saved: list[WorkflowGraph] = []
        for raw in await self._store.list_workflow_jsons(limit=500):
            try:
                saved.append(WorkflowGraph.model_validate_json(raw))
            except ValidationError:
                logger.warning("Skipped a stored workflow that no longer matches the graph schema.")
        return saved

    async def _handle_workflow_with_model(
        self, turn_id: str, req: CopilotTurnRequest, ko: bool, intent: CopilotIntentKind
    ) -> CopilotTurnResponse | None:
        """Run the workflow tool loop, or return None when no model answered."""
        result = await run_workflow_agent(
            llm=self._llm,
            executor=self._tool_executor,
            search_symbol=TOOL_DEF_BY_NAME["search_symbol"],
            message=req.message,
            ko=ko,
            model=req.model,
            history=[{"role": h.role, "text": h.text[:600]} for h in req.history[-6:]],
            open_workflow=req.active_workflow,
            selected_node_id=req.selected_node_id,
            saved=await self._saved_workflows(),
        )
        if result is None:
            return None
        response = await self._workflow_agent_reply(turn_id, ko, intent, result)
        return response.model_copy(
            update={
                "tool_calls": result.tool_calls,
                "skills_used": ["strategy_workbench"],
                "llm_used": True,
                "model_used": self._resolve_model_used(req.model, llm_used=True),
            }
        )

    async def _workflow_agent_reply(
        self, turn_id: str, ko: bool, intent: CopilotIntentKind, result: WorkflowAgentResult
    ) -> CopilotTurnResponse:
        if result.kind == "edit" and result.base and result.candidate and result.diff:
            return await self._propose_edit(
                turn_id,
                ko,
                base=result.base,
                candidate=result.candidate,
                diff=result.diff,
                operations=result.operations,
                requests=result.requests,
                reported_by_model=True,
                note=result.markdown,
            )
        if result.kind == "create" and result.candidate:
            return self._propose_create(
                turn_id, ko, result.candidate, result.requests, result.markdown
            )
        if result.kind == "delete" and result.delete_target:
            response = await self._propose_delete(turn_id, ko, result.delete_target)
            skipped = [r for r in result.requests if r.status == "not_done"]
            if skipped:
                report = "\n".join(_request_lines(skipped, ko))
                response = response.model_copy(
                    update={"reply_text": f"{response.reply_text}\n\n{report}"}
                )
            return response
        if result.kind == "ask":
            return CopilotTurnResponse(
                turn_id=turn_id,
                intent=intent,
                reply_text=result.markdown,
                suggestions=result.options[:5],
            )
        if result.kind == "answer":
            note = "> 바뀐 내용은 없어요." if ko else "> Nothing was changed."
            report = "\n".join(_request_lines(result.requests, ko))
            return CopilotTurnResponse(
                turn_id=turn_id,
                intent=intent,
                reply_text="\n\n".join(part for part in (result.markdown, report, note) if part),
            )
        return CopilotTurnResponse(
            turn_id=turn_id,
            intent=intent,
            reply_text=(
                "### 요청대로 고치지 못해서 아무것도 바꾸지 않았어요\n\n"
                "- AI가 만든 변경안이 검증을 통과하지 못했어요. 아래 사유를 보고 다시 요청해 주세요."
                if ko
                else "### The change could not be completed, so nothing was changed\n\n"
                "- The proposed edit did not pass validation. See the reasons below and try again."
            ),
            surfaces=_surface_bundle(
                f"patch_err_{turn_id}",
                [
                    A2UIComponentNode(
                        id="root",
                        component="DiagnosticsCard",
                        props={
                            "title": "워크플로우 변경 검증 실패" if ko else "Workflow change rejected",
                            "severity": "error",
                            "reasons": {"@path": "/view/reasons"},
                        },
                    )
                ],
                {"view": {"reasons": [i.message_ko if ko else i.message_en for i in result.issues]}},
            ),
        )

    async def _handle_edit_workflow(
        self,
        turn_id: str,
        req: CopilotTurnRequest,
        ko: bool,
        plan: RuleEditPlan | RuleRefusal | None,
    ) -> CopilotTurnResponse:
        if req.active_workflow is None or plan is None:
            return CopilotTurnResponse(
                turn_id=turn_id,
                intent="edit_workflow",
                reply_text=(
                    "### 열려 있는 전략 워크플로우가 없어요\n\n"
                    "- **스튜디오(`/studio`)**에서 기존 전략을 열거나, 지금 바로 새 전략 초안을 만들어 시작해 보세요."
                    if ko
                    else "### No active workflow open\n\n"
                    "- Open a workflow in **Studio (`/studio`)** or ask me to draft a new strategy first."
                ),
                suggestions=(
                    ["엔비디아 200만원어치 RSI 과매도 전략 만들어줘"]
                    if ko
                    else ["Build an NVDA RSI oversold strategy"]
                ),
            )
        if isinstance(plan, RuleRefusal):
            return self._refusal(
                turn_id,
                "edit_workflow",
                ko,
                clause=plan.clause,
                reason_ko=plan.reason_ko,
                reason_en=plan.reason_en,
            )
        preview = apply_workflow_patch(req.active_workflow, plan.operations)
        if preview.diff.base_hash == preview.diff.candidate_hash:
            return CopilotTurnResponse(
                turn_id=turn_id,
                intent="edit_workflow",
                reply_text=(
                    "### 이미 요청하신 상태예요\n\n- 바뀌는 내용이 없어요."
                    if ko
                    else "### The workflow already has these settings\n\n- Nothing would change."
                ),
            )
        return await self._propose_edit(
            turn_id,
            ko,
            base=req.active_workflow,
            candidate=preview.candidate,
            diff=preview.diff,
            operations=preview.operations,
            requests=[RequestOutcome(request=c, status="done") for c in plan.clauses],
            reported_by_model=False,
        )

    async def _propose_edit(
        self,
        turn_id: str,
        ko: bool,
        *,
        base: WorkflowGraph,
        candidate: WorkflowGraph,
        diff: WorkflowGraphDiff,
        operations: list[WorkflowPatchOp],
        requests: list[RequestOutcome],
        reported_by_model: bool,
        note: str = "",
    ) -> CopilotTurnResponse:
        deps = await self._store.list_workflow_schedule_deps(base.id)
        rec = await self._store.get_workflow_record(base.id)
        proposal = self._proposals.create(
            kind="workflow_patch",
            workflow_id=base.id,
            base_canvas_hash=diff.base_hash,
            base_saved_revision=rec[1] if rec is not None else None,
            candidate_graph=candidate,
            candidate_hash=diff.candidate_hash,
            diff=diff,
            operations=operations,
        )
        heading = (
            f"### `{candidate.name}` 변경안 검증 완료"
            if ko
            else f"### Validated edit for `{candidate.name}`"
        )
        return CopilotTurnResponse(
            turn_id=turn_id,
            intent="edit_workflow",
            reply_text=_proposal_reply(heading, note, requests, ko),
            surfaces=_workflow_change_surface(
                f"workflow_diff_{turn_id}",
                ko,
                title="워크플로우 변경 미리보기" if ko else "Workflow change preview",
                name=candidate.name,
                diff=diff,
                requests=requests,
                proposal=proposal,
                has_active_schedule=any(bool(d["enabled"]) for d in deps),
                reported_by_model=reported_by_model,
            ),
            proposal_id=proposal.proposal_id,
            proposal_signature=proposal.signature,
            candidate_graph=candidate,
            diff=diff,
        )

    def _propose_create(
        self,
        turn_id: str,
        ko: bool,
        candidate: WorkflowGraph,
        requests: list[RequestOutcome],
        note: str,
    ) -> CopilotTurnResponse:
        diff = describe_new_workflow(candidate)
        proposal = self._proposals.create(
            kind="workflow_create",
            workflow_id=candidate.id,
            base_canvas_hash="",
            candidate_graph=candidate,
            candidate_hash=diff.candidate_hash,
            diff=diff,
        )
        heading = (
            f"### 새 전략 `{candidate.name}` 초안 검증 완료"
            if ko
            else f"### Validated new workflow `{candidate.name}`"
        )
        return CopilotTurnResponse(
            turn_id=turn_id,
            intent="create_strategy",
            reply_text=_proposal_reply(heading, note, requests, ko),
            surfaces=_workflow_change_surface(
                f"workflow_new_{turn_id}",
                ko,
                title="새 전략 미리보기" if ko else "New workflow preview",
                name=candidate.name,
                diff=diff,
                requests=requests,
                proposal=proposal,
                has_active_schedule=False,
                reported_by_model=True,
            ),
            proposal_id=proposal.proposal_id,
            proposal_signature=proposal.signature,
            candidate_graph=candidate,
            diff=diff,
        )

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
                else "저장된 워크플로우가 아직 없어요."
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
                "- 실행 중인 스케줄 의존성을 확인했어요. 아래 카드에서 직접 확인한 뒤 진행해 주세요."
                if ko
                else f"### Dependency check complete for `{target.name}`\n\n"
                "- Review schedule dependencies in the confirmation card below."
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
        sym, display_name = _detect_symbol_from_text(req.message, req.active_symbol)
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
                    "fillLabel": "주문 폼에 채우기" if ko else "Fill order form",
                },
            )
        ]
        return CopilotTurnResponse(
            turn_id=turn_id,
            intent="prepare_order",
            reply_text=(
                f"### {display_name} (`{sym.canonical}`) 수동 주문 초안\n\n"
                "- **주문 폼에 채우기**를 누르면 수동 주문 창에 값만 채워집니다.\n"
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
        receipts = await self._store.list_receipts(
            outcomes=(
                DecisionOutcome.RISK_REJECTED,
                DecisionOutcome.BROKER_REJECTED,
                DecisionOutcome.BLOCKED_KILL_SWITCH,
                DecisionOutcome.SLEEP_MODE_BLOCKED,
            ),
            limit=5,
        )
        reasons = [describe_rejection(item, ko=ko) for item in receipts]
        if not reasons:
            reasons = [
                "최근 거절된 주문 기록이 없어요. (현재 안전 한도: 단일 주문 100만원 / 종목 비중 20% 기본)"
                if ko
                else "No recent rejected decision receipts found."
            ]
        surface_id = f"diag_{turn_id}"
        components = [
            A2UIComponentNode(
                id="root",
                component="DiagnosticsCard",
                props={
                    "title": "최근 주문 거절 진단 (Decision Receipts)" if ko else "Recent rejection diagnostics",
                    "severity": "warning" if receipts else "info",
                    "reasons": {"@path": "/view/reasons"},
                },
            )
        ]
        return CopilotTurnResponse(
            turn_id=turn_id,
            intent="diagnose_rejections",
            reply_text=(
                "### 최근 주문 거절 진단 완료\n\n"
                "- **Decision Receipts** 기록을 조회해 거절 원인을 정리했어요."
                if ko
                else "### Rejection diagnostics complete\n\n"
                "- Inspected recent **Decision Receipts** for rejection causes."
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
                    "### 설명할 전략이 열려 있지 않아요\n\n- **스튜디오(`/studio`)**에서 전략을 연 뒤 다시 물어보세요."
                    if ko
                    else "### No active workflow to explain\n\n- Open a strategy in **Studio (`/studio`)** first."
                ),
                llm_used=llm_used,
                model_used=model_used,
            )
        surface_id = f"explain_{turn_id}"
        components = [
            A2UIComponentNode(
                id="root",
                component="Card",
                children=["m1", "m2", "m3"],
                props={"title": f"현재 전략 요약 · {wf.name}" if ko else f"Strategy summary · {wf.name}"},
            ),
            A2UIComponentNode(
                id="m1",
                component="MetricRow",
                props={"label": "노드 / 연결" if ko else "Nodes / Edges", "value": {"@path": "/view/shape"}},
            ),
            A2UIComponentNode(
                id="m2",
                component="MetricRow",
                props={"label": "주문 방식" if ko else "Execution policy", "value": {"@path": "/view/policy"}},
            ),
            A2UIComponentNode(
                id="m3",
                component="Text",
                props={"text": {"@path": "/view/flow"}, "tone": "secondary"},
            ),
        ]
        node_chain = " → ".join(f"{n.id}({n.type})" for n in wf.nodes)
        return CopilotTurnResponse(
            turn_id=turn_id,
            intent="explain_workflow",
            reply_text=(
                f"### `{wf.name}` 전략 구조 요약\n\n"
                f"- 총 **{len(wf.nodes)}개 노드**, **{len(wf.edges)}개 연결**로 구성되어 있어요.\n"
                f"- 현재 주문 방식은 `{wf.execution_policy.value}`입니다."
                if ko
                else f"### Summary of `{wf.name}`\n\n"
                f"- Contains **{len(wf.nodes)} nodes** and **{len(wf.edges)} edges**.\n"
                f"- Execution policy: `{wf.execution_policy.value}`."
            ),
            surfaces=_surface_bundle(
                surface_id,
                components,
                {
                    "view": {
                        "shape": f"{len(wf.nodes)} / {len(wf.edges)}",
                        "policy": wf.execution_policy.value,
                        "flow": node_chain,
                    }
                },
            ),
            suggestions=(
                ["여기에 손절 -5% 가드 붙여줘", "비중을 15%로 바꿔줘", "이 전략 삭제해줘"]
                if ko
                else ["Add a -5% stop loss guard", "Set allocation to 15%", "Delete this strategy"]
            ),
            llm_used=llm_used,
            model_used=model_used,
        )

    async def _handle_general_help(
        self,
        turn_id: str,
        req: CopilotTurnRequest,
        ko: bool,
        llm_used: bool,
        model_used: str | None,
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
        if req.active_workflow is not None:
            context_bits.append(
                f"active_workflow={req.active_workflow.name} ({len(req.active_workflow.nodes)} nodes, {req.active_workflow.execution_policy.value})"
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
        )
        if agent_result is not None and agent_result.markdown:
            eff_model = model_used or self._resolve_model_used(req.model, llm_used=True)
            return CopilotTurnResponse(
                turn_id=turn_id,
                intent="general_help",
                reply_text=agent_result.markdown,
                suggestions=agent_result.suggestions or suggestions,
                tool_calls=agent_result.tool_calls,
                skills_used=agent_result.skills_used,
                llm_used=True,
                model_used=eff_model,
            )

        # Fallback: direct conversational Markdown reply if JSON agent loop didn't respond
        llm_reply = await self._try_llm_chat_reply(req, ko=ko)
        if llm_reply:
            eff_model = model_used or self._resolve_model_used(req.model, llm_used=True)
            return CopilotTurnResponse(
                turn_id=turn_id,
                intent="general_help",
                reply_text=llm_reply,
                suggestions=suggestions,
                llm_used=True,
                model_used=eff_model,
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

    async def _dispatch_action(self, req: CopilotActionRequest) -> CopilotActionResponse:
        action = req.action
        ko = req.locale == "ko"
        ctx = action.context

        if action.name == "preview_strategy_form":
            raw_prompt = str(ctx.get("prompt") or "RSI 과매도 전략")
            threshold = str(ctx.get("threshold") or "30").strip()
            fraction = str(ctx.get("equityFraction") or "0.15").strip()
            raw_policy = str(ctx.get("executionPolicy") or "APPROVAL_REQUIRED")
            # Never allow AUTO escalation via form action
            policy = (
                ExecutionPolicy.DRY_RUN
                if raw_policy == "DRY_RUN"
                else ExecutionPolicy.APPROVAL_REQUIRED
            )
            dna = StrategyDNAService(llm=self._llm)
            compiled = await dna.compile(StrategyDnaCompileRequest(prompt=raw_prompt))
            if compiled.graph is None:
                raise WorkflowValidationError(["Could not compile strategy parameters into a workflow."])
            graph = compiled.graph.model_copy(update={"execution_policy": policy})
            # Patch sizer fraction & first threshold deterministically
            patch_ops: list[WorkflowPatchOp] = []
            sizer = next((n for n in graph.nodes if n.type == "position_sizer"), None)
            if sizer is not None:
                patch_ops.append(
                    UpdateNodeConfigOp(node_id=sizer.id, changes={"equity_fraction": fraction})
                )
            cond = next(
                (n for n in graph.nodes if n.type == "condition_filter" and "threshold" in n.config),
                None,
            )
            if cond is not None and threshold:
                patch_ops.append(
                    UpdateNodeConfigOp(node_id=cond.id, changes={"threshold": threshold})
                )
            if patch_ops:
                preview = apply_workflow_patch(graph, patch_ops, allow_policy_escalation=False)
                graph = preview.candidate
            return CopilotActionResponse(
                ok=True,
                action_name=action.name,
                reply_text=(
                    f"선택하신 조건(비중 {int(Decimal(fraction) * 100)}%, {policy.value})을 스튜디오 초안에 반영했어요. 저장·실행은 직접 확인 후 진행해 주세요."
                    if ko
                    else "Applied your confirmed parameters to the Studio draft."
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
                    f"워크플로우 '{consumed.workflow_id}'를 안전하게 삭제했어요."
                    if ko
                    else f"Deleted workflow '{consumed.workflow_id}'."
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
