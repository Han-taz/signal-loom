"""Where the choice "sell only shares this strategy bought" is stored (D.1).

Released versions up to a1a4ff0 refuse to run a graph with a setting they do not know, and then its
stops do not run either. So `own_shares_only` never reaches `workflows.graph_json`. It is kept in the
column `own_shares_json` and written into each graph that the store returns.
"""

from __future__ import annotations

import json
from typing import Any

_KEY = "own_shares_only"
# As in `workflow/nodes.py`, which cannot be imported here.
_SELLING_NODE_TYPES = ("position_sizer", "rebalance_allocator")


def _selling_nodes(graph: dict[str, Any]) -> list[dict[str, Any]]:
    nodes = graph.get("nodes")
    return [
        node
        for node in (nodes if isinstance(nodes, list) else [])
        if isinstance(node, dict) and node.get("type") in _SELLING_NODE_TYPES
    ]


def take_out(graph_json: str, stored: str | None) -> tuple[str, str]:
    """The graph as every version can read it, and the choices of its nodes.

    `stored` is what the column held before. The upgrade's mark survives a save that changes no
    choice, so the user keeps being told about it.
    """
    try:
        graph = json.loads(graph_json)
    except ValueError:
        graph = None
    if not isinstance(graph, dict):
        return graph_json, "{}"  # reported where the graph is read
    chosen: dict[str, bool] = {}
    for node in _selling_nodes(graph):
        chosen[str(node.get("id"))] = (node.get("config") or {}).pop(_KEY, True) is not False
    before = json.loads(stored) if stored else {}
    upgraded = bool(before.get("by_upgrade")) and all(chosen.values())
    kept = {"nodes": chosen, "by_upgrade": upgraded, "told": bool(before.get("told"))}
    return (
        json.dumps(graph, ensure_ascii=False, separators=(",", ":")),
        json.dumps(kept, separators=(",", ":")),
    )


def put_in(graph_json: str, stored: str | None) -> str:
    """The graph with every choice spelled out. A node nobody chose for sells only its own shares."""
    try:
        graph = json.loads(graph_json)
    except ValueError:
        return graph_json
    chosen = json.loads(stored).get("nodes", {}) if stored else {}
    if not isinstance(graph, dict) or not _selling_nodes(graph):
        return graph_json
    for node in _selling_nodes(graph):
        node["config"] = {**(node.get("config") or {})}
        node["config"].setdefault(_KEY, chosen.get(str(node.get("id")), True))
    return json.dumps(graph, ensure_ascii=False, separators=(",", ":"))


def at_upgrade(graph_json: str) -> tuple[str, str]:
    """What `take_out` gives for a row from before the column."""
    try:
        graph = json.loads(graph_json)
    except ValueError:
        graph = None
    if not isinstance(graph, dict):
        return graph_json, "{}"
    never_chose = any(_KEY not in (node.get("config") or {}) for node in _selling_nodes(graph))
    return take_out(graph_json, json.dumps({"by_upgrade": never_chose}))
