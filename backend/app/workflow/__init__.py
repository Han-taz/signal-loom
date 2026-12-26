"""SignalLoom Workflow DAG Engine package.

Importing this package registers all built-in deterministic nodes in NODE_REGISTRY (B.4).
"""

from app.workflow import formula_condition as _formula_nodes  # noqa: F401
from app.workflow import nodes as _builtin_nodes  # noqa: F401
from app.workflow import universe_rank as _rank_nodes  # noqa: F401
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
from app.workflow.strategy_spec import (
    AIGuardSpec,
    EntryRuleSpec,
    ExitRuleSpec,
    IndicatorConditionSpec,
    PositionGuardSpec,
    RegimeFilterSpec,
    SizingSpec,
    StrategySpec,
)

__all__ = [
    "NODE_REGISTRY",
    "AIGuardSpec",
    "EntryRuleSpec",
    "ExecutionPolicy",
    "ExitRuleSpec",
    "IndicatorConditionSpec",
    "MarketDataProvider",
    "NodeContext",
    "NodeOutput",
    "NodeRunRecord",
    "NodeSignal",
    "NodeTypeDescriptor",
    "OHLCVBar",
    "PortfolioView",
    "PositionGuardSpec",
    "RegimeFilterSpec",
    "SignalDirection",
    "SizingSpec",
    "StrategySpec",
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
