"""Deterministic tests for Phase 0 safety foundations, Phase 1 patch algebra, and A2UI v1.0 Copilot."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.brokers.base import BrokerAdapter
from app.config import Settings
from app.copilot.a2ui import (
    A2UIComponentNode,
    A2UIEnvelope,
    CreateSurfaceBody,
    validate_json_pointer,
)
from app.copilot.proposals import WorkflowPatchProposalStore
from app.domain.errors import WorkflowRevisionConflictError, WorkflowValidationError
from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    BrokerOrderAck,
    Currency,
    Exchange,
    Quote,
    Symbol,
    TradingMode,
)
from app.main import create_app
from app.workflow.models import (
    ExecutionPolicy,
    UIPosition,
    WorkflowEdgeSpec,
    WorkflowGraph,
    WorkflowNodeSpec,
)
from app.workflow.patch_ops import (
    RemoveNodeOp,
    SetPolicyOp,
    UpdateNodeConfigOp,
    apply_workflow_patch,
)
from app.workflow.semantic_validator import full_document_hash, validate_workflow_semantics


def _sample_sma_graph(
    workflow_id: str = "wf-samsung-test",
    policy: ExecutionPolicy = ExecutionPolicy.APPROVAL_REQUIRED,
) -> WorkflowGraph:
    return WorkflowGraph(
        schema_version=1,
        id=workflow_id,
        name="삼성전자 테스트 전략",
        description="KRX:005930",
        execution_policy=policy,
        nodes=(
            WorkflowNodeSpec(
                id="data",
                type="ohlcv_data",
                config={"symbol": {"exchange": "KRX", "ticker": "005930"}, "lookback": 30},
                ui_position=UIPosition(x=40, y=120),
            ),
            WorkflowNodeSpec(
                id="fast_sma",
                type="indicator",
                config={"source_node_id": "data", "indicator": "sma", "period": 3},
                ui_position=UIPosition(x=280, y=80),
            ),
            WorkflowNodeSpec(
                id="slow_sma",
                type="indicator",
                config={"source_node_id": "data", "indicator": "sma", "period": 10},
                ui_position=UIPosition(x=280, y=200),
            ),
            WorkflowNodeSpec(
                id="cross",
                type="condition_filter",
                config={
                    "left_node_id": "fast_sma",
                    "left_field": "value",
                    "operator": "gt",
                    "right_node_id": "slow_sma",
                    "right_field": "value",
                    "emit_direction": "bullish",
                    "else_direction": "bearish",
                },
                ui_position=UIPosition(x=540, y=120),
            ),
            WorkflowNodeSpec(
                id="sizer",
                type="position_sizer",
                config={"signal_node_id": "cross", "sizing_mode": "percent_of_equity", "equity_fraction": "0.10"},
                ui_position=UIPosition(x=780, y=120),
            ),
            WorkflowNodeSpec(
                id="intent",
                type="order_intent",
                config={"source_node_id": "sizer", "order_kind": "market"},
                ui_position=UIPosition(x=1020, y=120),
            ),
        ),
        edges=(
            WorkflowEdgeSpec(id="e1", source="data", target="fast_sma"),
            WorkflowEdgeSpec(id="e2", source="data", target="slow_sma"),
            WorkflowEdgeSpec(id="e3", source="fast_sma", target="cross"),
            WorkflowEdgeSpec(id="e4", source="slow_sma", target="cross"),
            WorkflowEdgeSpec(id="e5", source="cross", target="sizer"),
            WorkflowEdgeSpec(id="e6", source="sizer", target="intent"),
        ),
    )


class _QuoteRecordingBroker(BrokerAdapter):
    def __init__(self) -> None:
        self.submitted_orders: list[ApprovedOrder] = []

    @property
    def name(self) -> str:
        return "fake-kis"

    @property
    def mode(self) -> TradingMode:
        return TradingMode.PAPER

    async def get_quote(self, symbol: Symbol) -> Quote:
        price = Decimal("70000") if symbol.exchange == Exchange.KRX else Decimal("125.00")
        ccy = Currency.KRW if symbol.exchange == Exchange.KRX else Currency.USD
        return Quote(
            symbol=symbol,
            last_price=price,
            currency=ccy,
            volume=1_000_000,
            as_of_utc=datetime.now(UTC),
        )

    async def get_account_snapshot(self) -> AccountSnapshot:  # pragma: no cover
        raise NotImplementedError

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:  # pragma: no cover
        self.submitted_orders.append(order)
        raise AssertionError("Copilot must NEVER submit broker orders")

    async def cancel_order(self, symbol: Symbol, broker_order_id: str) -> BrokerOrderAck:  # pragma: no cover
        raise NotImplementedError

    async def close(self) -> None:
        return None


def test_phase0_semantic_validator_rejects_dangling_refs_and_financial_floats() -> None:
    good = _sample_sma_graph()
    validate_workflow_semantics(good)

    # 1. Dangling signal_node_id rejected
    bad_nodes = list(good.nodes)
    bad_nodes[4] = bad_nodes[4].model_copy(
        update={"config": {**bad_nodes[4].config, "signal_node_id": "nonexistent_node"}}
    )
    bad_ref_graph = good.model_copy(update={"nodes": tuple(bad_nodes)})
    with pytest.raises(WorkflowValidationError) as exc_ref:
        validate_workflow_semantics(bad_ref_graph)
    assert any("nonexistent" in r for r in exc_ref.value.reasons)

    # 2. Raw binary float in financial field equity_fraction rejected (G.6)
    float_nodes = list(good.nodes)
    float_nodes[4] = float_nodes[4].model_copy(
        update={"config": {**float_nodes[4].config, "equity_fraction": 0.15}}
    )
    float_graph = good.model_copy(update={"nodes": tuple(float_nodes)})
    with pytest.raises(WorkflowValidationError) as exc_flt:
        validate_workflow_semantics(float_graph)
    assert any("float" in r for r in exc_flt.value.reasons)

    # 3. full_document_hash changes when execution_policy changes
    h1 = full_document_hash(good)
    h2 = full_document_hash(good.model_copy(update={"execution_policy": ExecutionPolicy.DRY_RUN}))
    assert h1 != h2


def test_phase1_patch_algebra_preserves_coords_and_blocks_auto_escalation() -> None:
    base = _sample_sma_graph(policy=ExecutionPolicy.APPROVAL_REQUIRED)

    # Policy escalation to AUTO must be rejected in conversational mode
    with pytest.raises(WorkflowValidationError):
        apply_workflow_patch(
            base,
            [SetPolicyOp(execution_policy=ExecutionPolicy.AUTO)],
            allow_policy_escalation=False,
        )

    # Tighten policy + update equity fraction preserves all existing coordinates
    preview = apply_workflow_patch(
        base,
        [
            UpdateNodeConfigOp(node_id="sizer", changes={"equity_fraction": "0.15"}),
            SetPolicyOp(execution_policy=ExecutionPolicy.DRY_RUN),
        ],
    )
    assert preview.candidate.execution_policy == ExecutionPolicy.DRY_RUN
    assert preview.diff.modified_nodes[0].node_id == "sizer"
    assert [n.ui_position for n in preview.candidate.nodes] == [n.ui_position for n in base.nodes]

    # Removing a single-chain node cleanly bypasses upstream -> downstream
    with_guard = apply_workflow_patch(
        base,
        [
            UpdateNodeConfigOp(node_id="sizer", changes={"equity_fraction": "0.12"}),
        ],
    ).candidate
    # Validate removing an unreferenced node rejects missing target
    with pytest.raises(WorkflowValidationError):
        apply_workflow_patch(with_guard, [RemoveNodeOp(node_id="missing_node")])


def test_a2ui_pointer_and_proposal_security_rejections() -> None:
    assert validate_json_pointer("/form/equityFraction") == "/form/equityFraction"
    assert validate_json_pointer("/view/headline") == "/view/headline"

    for bad in ("/", "/__proto__/x", "/form/constructor", "/secrets/api_key", "/form/a~2b", "no-slash"):
        with pytest.raises(ValueError):
            validate_json_pointer(bad)

    # Unknown component rejected by Pydantic A2UIComponentNode
    with pytest.raises(ValidationError):
        A2UIComponentNode(id="x", component="RawScriptTag")  # type: ignore[arg-type]

    # Envelope enforces sendDataModel=False and single operation
    env = A2UIEnvelope(createSurface=CreateSurfaceBody(surfaceId="surf_1"))
    assert env.createSurface is not None and env.createSurface.sendDataModel is False

    # Proposal HMAC signature, staleness, expiry, and single-use replay rejection
    store = WorkflowPatchProposalStore()
    wf = _sample_sma_graph()
    base_hash = full_document_hash(wf)
    prop = store.create(
        kind="workflow_patch",
        workflow_id=wf.id,
        base_canvas_hash=base_hash,
        candidate_graph=wf,
        candidate_hash=base_hash,
    )
    with pytest.raises(WorkflowValidationError):
        store.consume(proposal_id=prop.proposal_id, signature="tampered", current_canvas_hash=base_hash)
    with pytest.raises(WorkflowRevisionConflictError):
        store.consume(proposal_id=prop.proposal_id, signature=prop.signature, current_canvas_hash="different_hash")
    with pytest.raises(WorkflowValidationError):
        store.consume(
            proposal_id=prop.proposal_id,
            signature=prop.signature,
            current_canvas_hash=base_hash,
            now_utc=datetime.now(UTC) + timedelta(minutes=30),
        )

    prop2 = store.create(
        kind="workflow_patch",
        workflow_id=wf.id,
        base_canvas_hash=base_hash,
        candidate_graph=wf,
        candidate_hash=base_hash,
    )
    consumed = store.consume(proposal_id=prop2.proposal_id, signature=prop2.signature, current_canvas_hash=base_hash)
    assert consumed.status == "consumed"
    # Second consume (replay) MUST fail
    with pytest.raises(WorkflowValidationError):
        store.consume(proposal_id=prop2.proposal_id, signature=prop2.signature, current_canvas_hash=base_hash)


def test_copilot_end_to_end_crud_revisions_schedule_guard_and_zero_broker_orders(tmp_path: Path) -> None:
    broker = _QuoteRecordingBroker()
    cfg = Settings(
        trading_mode=TradingMode.PAPER,
        database_path=tmp_path / "signalloom.db",
        llm_api_base_url="",
    )
    app = create_app(settings=cfg, broker=broker, start_scheduler=False)

    with TestClient(app) as client:
        wf = _sample_sma_graph()
        # 1. Save workflow with CAS expected_revision=0 -> rev 1
        r_save = client.post("/api/v1/workflows?expected_revision=0", json=wf.model_dump(mode="json"))
        assert r_save.status_code == 201
        assert r_save.headers["x-workflow-revision"] == "1"

        # Stale expected_revision=0 must return 409 Conflict
        r_conflict = client.post("/api/v1/workflows?expected_revision=0", json=wf.model_dump(mode="json"))
        assert r_conflict.status_code == 409

        # 2. Attach an enabled schedule -> delete MUST be rejected with 409!
        r_sched = client.post(
            "/api/v1/schedules",
            json={
                "schedule_id": "sched-1",
                "workflow_id": wf.id,
                "name": "테스트 스케줄",
                "enabled": True,
                "interval_seconds": 300,
                "execution_policy": "DRY_RUN",
                "market_hours_only": True,
            },
        )
        assert r_sched.status_code == 201
        deps = client.get(f"/api/v1/workflows/{wf.id}/dependencies").json()
        assert deps["has_active_schedule"] is True
        assert deps["can_delete"] is False
        assert client.delete(f"/api/v1/workflows/{wf.id}").status_code == 409

        # 3. Conversational Expert Workflow Edit: add RSI <= 35 + stop loss -5%
        r_edit = client.post(
            "/api/v1/copilot/turn",
            json={
                "message": "여기에 RSI 35 이하 조건 추가하고 손절 -5% 가드 붙여줘",
                "page": "/studio",
                "locale": "ko",
                "active_workflow": wf.model_dump(mode="json"),
            },
        )
        assert r_edit.status_code == 200
        edit_data = r_edit.json()
        assert edit_data["intent"] == "edit_workflow"
        assert edit_data["proposal_id"] is not None
        assert len(edit_data["surfaces"]) == 3
        assert any("rsi_14" in n["id"] for n in edit_data["candidate_graph"]["nodes"])
        assert any(n["type"] == "position_guard" for n in edit_data["candidate_graph"]["nodes"])
        assert any(n["type"] == "logic_gate" for n in edit_data["candidate_graph"]["nodes"])

        # Apply signed proposal -> returns validated candidate graph
        r_apply = client.post(
            "/api/v1/copilot/action",
            json={
                "action": {
                    "version": "1.0",
                    "name": "apply_proposal",
                    "surfaceId": edit_data["surfaces"][0]["createSurface"]["surfaceId"],
                    "sourceComponentId": "root",
                    "timestamp": datetime.now(UTC).isoformat(),
                    "context": {
                        "proposalId": edit_data["proposal_id"],
                        "proposalSignature": edit_data["proposal_signature"],
                    },
                },
                "locale": "ko",
                "active_workflow": wf.model_dump(mode="json"),
            },
        )
        assert r_apply.status_code == 200
        assert r_apply.json()["applied_graph"] is not None

        # 4. Conversational strategy draft exposes 200만원 budget ambiguity (never silent AUTO)
        r_create = client.post(
            "/api/v1/copilot/turn",
            json={
                "message": "엔비디아 200만원어치 RSI 과매도 전략 만들어줘",
                "page": "/studio",
                "locale": "ko",
            },
        )
        assert r_create.status_code == 200
        c_data = r_create.json()
        assert c_data["intent"] == "create_strategy"
        assert c_data["candidate_graph"]["execution_policy"] != "AUTO"
        data_model = c_data["surfaces"][2]["updateDataModel"]["value"]
        assert "2,000,000원" in data_model["view"]["assumptionNote"]

        # 5. Conversational order draft computes exact integer shares & submits ZERO broker orders
        r_ord = client.post(
            "/api/v1/copilot/turn",
            json={
                "message": "삼성전자 지금 얼마야? 100만원 안에서 지정가로 살 준비해줘",
                "page": "/",
                "locale": "ko",
            },
        )
        assert r_ord.status_code == 200
        ord_data = r_ord.json()
        assert ord_data["intent"] == "prepare_order"
        assert ord_data["order_draft"]["ticker"] == "005930"
        assert ord_data["order_draft"]["quantity"] == "14"  # floor(1,000,000 / 70,000) == 14
        assert broker.submitted_orders == []

        # 6. JSONL stream endpoint emits valid newline-delimited A2UI v1.0 frames
        r_stream = client.post(
            "/api/v1/copilot/stream",
            json={"message": "내 전략 왜 자꾸 거절돼?", "page": "/", "locale": "ko"},
        )
        assert r_stream.status_code == 200
        lines = [json.loads(line) for line in r_stream.text.strip().splitlines()]
        assert lines[0]["type"] == "meta"
        assert lines[-1]["type"] == "done"
        assert any("createSurface" in ln for ln in lines)

        # 7. Pause schedule -> conversational delete confirmation succeeds
        assert client.post("/api/v1/schedules/sched-1/toggle", json={"enabled": False}).status_code == 200
        r_del_turn = client.post(
            "/api/v1/copilot/turn",
            json={"message": "삼성전자 테스트 전략 삭제해줘", "page": "/studio", "locale": "ko"},
        )
        assert r_del_turn.status_code == 200
        del_data = r_del_turn.json()
        assert del_data["delete_target_id"] == wf.id
        r_del_ok = client.post(
            "/api/v1/copilot/action",
            json={
                "action": {
                    "version": "1.0",
                    "name": "confirm_delete_workflow",
                    "surfaceId": del_data["surfaces"][0]["createSurface"]["surfaceId"],
                    "sourceComponentId": "root",
                    "timestamp": datetime.now(UTC).isoformat(),
                    "context": {
                        "proposalId": del_data["proposal_id"],
                        "proposalSignature": del_data["proposal_signature"],
                    },
                },
                "locale": "ko",
            },
        )
        assert r_del_ok.status_code == 200
        assert r_del_ok.json()["deleted_workflow_id"] == wf.id
        assert client.get(f"/api/v1/workflows/{wf.id}").status_code == 404

        # 8. General greeting/chat returns structured Markdown + clickable follow-up suggestions
        r_hi = client.post(
            "/api/v1/copilot/turn",
            json={"message": "ㅎㅇ", "page": "/", "locale": "ko"},
        )
        assert r_hi.status_code == 200
        hi_data = r_hi.json()
        assert hi_data["intent"] == "general_help"
        assert "### " in hi_data["reply_text"]
        assert "- **" in hi_data["reply_text"]
        assert len(hi_data["suggestions"]) >= 2
        tid = hi_data["thread_id"]
        assert isinstance(tid, str) and tid.startswith("thr-")

        # 9. Thread persistence: follow-up turn appends to same thread, survives list/get, and deletes cleanly
        r_follow = client.post(
            "/api/v1/copilot/turn",
            json={
                "message": "삼성전자 지금 얼마야? 100만원 안에서 지정가로 살 준비해줘",
                "page": "/",
                "locale": "ko",
                "thread_id": tid,
            },
        )
        assert r_follow.status_code == 200
        assert r_follow.json()["thread_id"] == tid

        r_threads = client.get("/api/v1/copilot/threads")
        assert r_threads.status_code == 200
        matching = [t for t in r_threads.json() if t["thread_id"] == tid]
        assert len(matching) == 1
        assert matching[0]["message_count"] == 4

        r_detail = client.get(f"/api/v1/copilot/threads/{tid}")
        assert r_detail.status_code == 200
        detail = r_detail.json()
        assert len(detail["messages"]) == 4
        assert detail["messages"][0]["role"] == "user"
        assert detail["messages"][0]["text"] == "ㅎㅇ"
        assert detail["messages"][3]["order_draft"]["ticker"] == "005930"
        assert len(detail["messages"][3]["surfaces"]) == 3

        # Nonexistent thread rejected with 404
        assert client.get("/api/v1/copilot/threads/thr-does-not-exist").status_code == 404
        assert client.delete("/api/v1/copilot/threads/thr-does-not-exist").status_code == 404

        # Delete thread cascades cleanly
        r_del_thread = client.delete(f"/api/v1/copilot/threads/{tid}")
        assert r_del_thread.status_code == 200
        assert r_del_thread.json()["deleted"] is True
        assert client.get(f"/api/v1/copilot/threads/{tid}").status_code == 404

        # 10. Capabilities endpoint exposes modular Skills & read-only Tools
        r_caps = client.get("/api/v1/copilot/capabilities")
        assert r_caps.status_code == 200
        caps = r_caps.json()
        skill_ids = {s["id"] for s in caps["skills"]}
        tool_names = {t["name"] for t in caps["tools"]}
        assert {"stock_analysis", "portfolio_audit", "strategy_workbench", "market_radar_and_gurus"} <= skill_ids
        assert {"search_symbol", "get_live_quote", "get_technical_analysis", "get_portfolio_summary"} <= tool_names


def test_copilot_agent_multi_step_tool_calling_and_unknown_tool_rejection(tmp_path: Path) -> None:
    """Prove the ReAct agent loop calls live read-only tools, persists traces, and rejects unknown tools."""

    class _ToolCallingFakeLLM:
        def __init__(self) -> None:
            self.json_calls = 0

        def has_any_provider(self) -> bool:
            return True

        def resolve_effective_model_ref(self, requested_model: str | None) -> str:
            return requested_model or "fake/agent-model"

        async def evaluate_signal(self, **kwargs: object) -> object:  # pragma: no cover
            raise NotImplementedError

        async def list_models(self, *, refresh: bool = False) -> list[str]:
            return ["fake/agent-model"]

        async def close(self) -> None:
            return None

        async def complete_json(
            self,
            *,
            system_prompt: str,
            user_prompt: str,
            model: str | None = None,
            max_tokens: int = 1200,
        ) -> str:
            self.json_calls += 1
            if "classify Korean/English" in system_prompt:
                return json.dumps({"intent": "general_help", "reply_hint": "조회합니다."})
            payload = json.loads(user_prompt)
            obs = payload.get("tool_observations") or []
            if not obs:
                return json.dumps(
                    {
                        "type": "tool_calls",
                        "calls": [
                            {"name": "search_symbol", "arguments": {"query": "삼성전자"}},
                            {"name": "get_live_quote", "arguments": {"exchange": "KRX", "ticker": "005930"}},
                            {"name": "nonexistent_order_submit", "arguments": {}},
                        ],
                    }
                )
            return json.dumps(
                {
                    "type": "final",
                    "markdown": "### 삼성전자 (`KRX:005930`) 실시간 점검\n\n- **현재가**: 70,000원",
                    "suggestions": ["삼성전자 100만원 안에서 지정가로 살 준비해줘"],
                }
            )

    broker = _QuoteRecordingBroker()
    cfg = Settings(
        trading_mode=TradingMode.PAPER,
        database_path=tmp_path / "agent.db",
        llm_api_base_url="",
    )
    app = create_app(
        settings=cfg,
        broker=broker,
        llm=_ToolCallingFakeLLM(),  # type: ignore[arg-type]
        start_scheduler=False,
    )
    with TestClient(app) as client:
        r = client.post(
            "/api/v1/copilot/turn",
            json={"message": "삼성전자 좀 봐줘", "page": "/", "locale": "ko"},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["llm_used"] is True
        assert "stock_analysis" in body["skills_used"]
        assert "70,000원" in body["reply_text"]
        by_tool = {tc["tool"]: tc for tc in body["tool_calls"]}
        assert by_tool["search_symbol"]["ok"] is True
        assert by_tool["get_live_quote"]["ok"] is True
        assert "70,000원" in by_tool["get_live_quote"]["summary"]
        # Unknown/disallowed tool MUST be rejected cleanly with ok=False
        assert by_tool["nonexistent_order_submit"]["ok"] is False
        assert broker.submitted_orders == []

        # Tool traces persist in SQLite and reload cleanly
        tid = body["thread_id"]
        detail = client.get(f"/api/v1/copilot/threads/{tid}").json()
        assert len(detail["messages"][1]["tool_calls"]) == 3
        assert "stock_analysis" in detail["messages"][1]["skills_used"]
