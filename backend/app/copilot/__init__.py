"""SignalLoom A2UI v1.0 declarative surface protocol, signed proposals, and Copilot orchestrator."""

from app.copilot.a2ui import (
    A2UI_CATALOG_ID,
    A2UI_VERSION,
    ALLOWED_COMPONENT_TYPES,
    A2UIActionPayload,
    A2UIComponentNode,
    A2UIEnvelope,
    CreateSurfaceBody,
    DeleteSurfaceBody,
    UpdateComponentsBody,
    UpdateDataModelBody,
    validate_json_pointer,
)
from app.copilot.proposals import ProposalRecord, WorkflowPatchProposalStore

__all__ = [
    "A2UI_CATALOG_ID",
    "A2UI_VERSION",
    "ALLOWED_COMPONENT_TYPES",
    "A2UIActionPayload",
    "A2UIComponentNode",
    "A2UIEnvelope",
    "CreateSurfaceBody",
    "DeleteSurfaceBody",
    "ProposalRecord",
    "UpdateComponentsBody",
    "UpdateDataModelBody",
    "WorkflowPatchProposalStore",
    "validate_json_pointer",
]
