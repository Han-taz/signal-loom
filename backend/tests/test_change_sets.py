"""Each requested change can be applied or dropped, and no part of a message is lost."""

from __future__ import annotations

import itertools
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.copilot.change_set import (
    ChangeSetStore,
    EditStep,
)
from app.domain.errors import WorkflowRevisionConflictError, WorkflowValidationError
from app.workflow.models import WorkflowGraph
from app.workflow.patch_ops import AddNodeOp, SetPolicyOp, UpdateNodeConfigOp, apply_workflow_patch
from tests.test_chat_edits import (
    _client,
    _say,
    _workflow,
)

Json = dict[str, Any]
BASE = WorkflowGraph.model_validate(_workflow())

STOP = EditStep(
    "손절 7% 추가",
    (
        AddNodeOp(
            node_id="guard",
            node_type="position_guard",
            config={"source_node_id": "ai", "stop_loss_pct": "0.07"},
            connect_to=["sizer"],
        ),
    ),
)
SIZE = EditStep("비중 20%", (UpdateNodeConfigOp(node_id="sizer", changes={"equity_fraction": "0.20"}),))
PROFIT = EditStep("익절 15%", (UpdateNodeConfigOp(node_id="guard", changes={"take_profit_pct": "0.15"}),))
STEPS = [STOP, SIZE, PROFIT]


def config(graph: WorkflowGraph, node_id: str) -> Json:
    return dict(graph.node_map()[node_id].config)


def test_changes_stand_alone_unless_one_needs_another() -> None:
    changes = ChangeSetStore().create(BASE, STEPS).changes
    assert [(c.change_id, c.request, c.requires) for c in changes] == [
        ("c1", "손절 7% 추가", []),
        ("c2", "비중 20%", []),
        ("c3", "익절 15%", ["c1"]),
    ]
    assert changes[1].node_ids == ["sizer"]


def test_every_allowed_order_of_clicks_ends_in_the_same_graph() -> None:
    everything = apply_workflow_patch(BASE, [op for s in STEPS for op in s.operations]).candidate
    for order in itertools.permutations(["c1", "c2", "c3"]):
        if order.index("c3") < order.index("c1"):
            continue
        store = ChangeSetStore()
        view, graph = store.create(BASE, STEPS), BASE
        for change_id in order:
            graph = store.select(view.change_set_id, [change_id], graph, remember=True).graph
        assert graph == everything


def test_undo_leads_back_to_a_graph_the_set_still_accepts() -> None:
    store = ChangeSetStore()
    set_id = store.create(BASE, STEPS).change_set_id
    store.select(set_id, ["c1"], BASE, remember=True)
    after_undo = store.select(set_id, ["c2"], BASE, remember=True)
    assert after_undo.applied == ["c2"]
    assert "guard" not in after_undo.graph.node_map()
    assert config(after_undo.graph, "sizer")["equity_fraction"] == "0.20"


def test_refusals() -> None:
    store = ChangeSetStore()
    set_id = store.create(BASE, STEPS).change_set_id
    with pytest.raises(WorkflowValidationError, match="also needs c1"):
        store.select(set_id, ["c3"], BASE, remember=True)
    with pytest.raises(WorkflowValidationError, match="Unknown change"):
        store.select(set_id, ["c9"], BASE, remember=True)
    first = store.select(set_id, ["c1"], BASE, remember=True)
    with pytest.raises(WorkflowValidationError, match="already applied"):
        store.select(set_id, ["c1"], first.graph, remember=True)

    edited = BASE.model_copy(update={"name": "내가 바꾼 이름"})
    with pytest.raises(WorkflowRevisionConflictError):
        store.select(set_id, ["c2"], edited, remember=True)
    shown = store.select(set_id, ["c2"], BASE, remember=False).graph
    with pytest.raises(WorkflowRevisionConflictError):
        store.select(set_id, ["c1"], shown, remember=True)

    dropped = store.drop(set_id, ["c1"])
    assert [c.dropped for c in dropped.changes] == [True, False, True]
    with pytest.raises(WorkflowValidationError, match="dropped"):
        store.select(set_id, ["c1"], BASE, remember=True)

    late = datetime.now(UTC) + timedelta(hours=2)
    with pytest.raises(WorkflowValidationError, match="expired"):
        store.select(set_id, ["c2"], BASE, remember=True, now=late)
    with pytest.raises(KeyError):
        store.get("chg-unknown")


def test_a_change_never_raises_the_permission() -> None:
    step = EditStep("자동 주문", (SetPolicyOp.model_validate({"execution_policy": "AUTO"}),))
    with pytest.raises(WorkflowValidationError):
        ChangeSetStore().create(BASE, [step])


def test_accept_only_the_stop_over_http_then_undo_it(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        body = _say(client, "손절 7% 넣고 비중 20%로 바꿔주면 좋겠어", _workflow())
        changes = body["extras"]["change_set"]
        assert [c["request"] for c in changes["changes"]] == ["손절 7% 넣고", "비중 20%로 바꿔주면 좋겠어"]
        assert [c["title_ko"].split(":")[0] for c in changes["changes"]] == ["손절 추가", "비중"]
        assert body["extras"]["not_understood"] == []
        url = f"/api/v1/agent/change-sets/{changes['change_set_id']}"

        chosen = {"change_ids": ["c1"], "active_workflow": _workflow()}
        preview = client.post(f"{url}/preview", json=chosen).json()
        applied = client.post(f"{url}/apply", json=chosen).json()
        assert preview["graph"] == applied["graph"]
        assert applied["applied"] == ["c1"]
        nodes = {n["id"]: n["config"] for n in applied["graph"]["nodes"]}
        assert nodes["pos_guard"]["stop_loss_pct"] == "0.07"
        assert any("7% 내리면 모두 팔아요" in line for line in applied["rule_ko"])
        assert nodes["sizer"]["equity_fraction"] == "0.10"
        assert client.get("/api/v1/workflows").json() == [], "only the user saves"

        undone = client.post(f"{url}/apply", json={"change_ids": ["c2"], "active_workflow": _workflow()})
        assert undone.json()["applied"] == ["c2"]
        stale = {"change_ids": ["c2"], "active_workflow": {**_workflow(), "name": "다른 이름"}}
        assert client.post(f"{url}/apply", json=stale).status_code == 409
        assert client.post(f"{url}/drop", json={"change_ids": ["c1"]}).json()["changes"][0]["dropped"]
        assert client.post(f"{url}/apply", json=chosen).status_code == 422
        assert client.get("/api/v1/agent/change-sets/chg-nope").status_code == 404

        detail = client.get(f"/api/v1/copilot/threads/{body['thread_id']}").json()
        assert detail["messages"][-1]["extras"]["change_set"]["change_set_id"] == changes["change_set_id"]


def test_without_a_model_every_clause_that_failed_is_listed(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        body = _say(client, "보름달이면 매수 추가하고 손절 7% 추가하고 무지개 노드 삭제해줘", _workflow())
        texts = [n["text"] for n in body["extras"]["not_understood"]]
        assert len(texts) == 2 and "보름달" in texts[0] and "무지개" in texts[1]
        assert body["extras"]["change_set"] is None

        body = _say(client, "손절 7% 추가하고 비중 20%로 바꿔줘", _workflow())
        assert len(body["extras"]["change_set"]["changes"]) == 2
        assert json.dumps(body["extras"]["not_understood"]) == "[]"
