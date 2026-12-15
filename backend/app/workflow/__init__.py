"""SignalLoom Workflow DAG Engine package.

Importing this package registers all built-in deterministic nodes in NODE_REGISTRY (B.4).
"""

from app.workflow import nodes as _builtin_nodes  # noqa: F401
from app.workflow.models import (
    ExecutionPolicy,
    NodeOutput,
    NodeRunRecord,
    NodeSignal,
    NodeTypeDescriptor,
    OHLCVBar,
    SignalDirection,
    UIPosition,
    WorkflowEdgeSpec,
    WorkflowGraph,
    WorkflowNodeSpec,
    WorkflowRunResult,
)
from app.workflow.registry import (
    NODE_REGISTRY,
    MarketDataProvider,
    NodeContext,
    PortfolioView,
    WorkflowNode,
    build_node,
    describe_registered_nodes,
    register_node,
    validate_graph_nodes,
)
from app.workflow.runner import WorkflowRunner

__all__ = [
    "NODE_REGISTRY",
    "ExecutionPolicy",
    "MarketDataProvider",
    "NodeContext",
    "NodeOutput",
    "NodeRunRecord",
    "NodeSignal",
    "NodeTypeDescriptor",
    "OHLCVBar",
    "PortfolioView",
    "SignalDirection",
    "UIPosition",
    "WorkflowEdgeSpec",
    "WorkflowGraph",
    "WorkflowNode",
    "WorkflowNodeSpec",
    "WorkflowRunResult",
    "WorkflowRunner",
    "build_node",
    "describe_registered_nodes",
    "register_node",
    "validate_graph_nodes",
]
