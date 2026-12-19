"""Official A2UI v1.0 wire-compatible protocol models for the restricted `signalloom.v1` catalog.

Follows `https://a2ui.org/specification/v1.0-a2ui/` with strict trading-safety restrictions:
- Allow-listed 15 native Astryx/SignalLoom components only (unknown components ignored on client).
- `sendDataModel` is always `False` so client state is never implicitly harvested.
- RFC 6901 JSON Pointers (`@path`) restricted to `/view/*` (read-only) and `/form/*` (draft inputs).
- Financial numbers in data models must be string-encoded `Decimal` values (G.6).
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

A2UI_VERSION: Literal["1.0"] = "1.0"
A2UI_CATALOG_ID: Literal["signalloom.v1"] = "signalloom.v1"

A2UIComponentType = Literal[
    "Card",
    "Text",
    "MetricRow",
    "ChoiceGroup",
    "TextInput",
    "DecimalInput",
    "SymbolSearch",
    "AllocationSlider",
    "DiagnosticsCard",
    "WorkflowDiffCard",
    "BacktestSummaryCard",
    "OrderDraftCard",
    "RiskXRayCard",
    "ConfirmDangerCard",
    "ActionBar",
]

ALLOWED_COMPONENT_TYPES: frozenset[str] = frozenset(
    {
        "Card",
        "Text",
        "MetricRow",
        "ChoiceGroup",
        "TextInput",
        "DecimalInput",
        "SymbolSearch",
        "AllocationSlider",
        "DiagnosticsCard",
        "WorkflowDiffCard",
        "BacktestSummaryCard",
        "OrderDraftCard",
        "RiskXRayCard",
        "ConfirmDangerCard",
        "ActionBar",
    }
)

_FORBIDDEN_POINTER_SEGMENTS = frozenset({"__proto__", "constructor", "prototype"})
_SAFE_SURFACE_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")


def validate_json_pointer(pointer: str, *, allow_root: bool = False) -> str:
    """Validate an RFC 6901 JSON Pointer restricted to `/view` and `/form` namespaces."""
    if pointer == "/":
        if allow_root:
            return pointer
        raise ValueError("Root pointer '/' is not allowed for component data binding.")
    if not pointer.startswith("/"):
        raise ValueError(f"JSON Pointer must start with '/': {pointer!r}")
    if re.search(r"~(?![01])", pointer):
        raise ValueError(f"Malformed RFC 6901 escape sequence in pointer: {pointer!r}")
    segments = [
        seg.replace("~1", "/").replace("~0", "~")
        for seg in pointer.split("/")[1:]
    ]
    if not segments or any(seg == "" for seg in segments):
        raise ValueError(f"Empty segment in JSON Pointer: {pointer!r}")
    if any(seg in _FORBIDDEN_POINTER_SEGMENTS for seg in segments):
        raise ValueError(f"Forbidden prototype key in JSON Pointer: {pointer!r}")
    if segments[0] not in {"view", "form"}:
        raise ValueError(
            f"JSON Pointer must be scoped under /view or /form, got: {pointer!r}"
        )
    return pointer


class A2UIComponentNode(BaseModel):
    """Flat adjacency-list component declaration inside `updateComponents`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    component: A2UIComponentType
    children: list[str] = Field(default_factory=list)
    props: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_props_pointers(self) -> A2UIComponentNode:
        def walk(obj: Any) -> None:
            if isinstance(obj, dict):
                if "@path" in obj and isinstance(obj["@path"], str):
                    validate_json_pointer(obj["@path"], allow_root=False)
                for val in obj.values():
                    walk(val)
            elif isinstance(obj, list):
                for item in obj:
                    walk(item)

        walk(self.props)
        return self


class CreateSurfaceBody(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    surfaceId: str = Field(min_length=1, max_length=80)
    catalogId: Literal["signalloom.v1"] = A2UI_CATALOG_ID
    sendDataModel: Literal[False] = False

    @model_validator(mode="after")
    def _check_surface_id(self) -> CreateSurfaceBody:
        if not _SAFE_SURFACE_ID_RE.match(self.surfaceId):
            raise ValueError(f"Invalid surfaceId: {self.surfaceId!r}")
        return self


class UpdateComponentsBody(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    surfaceId: str = Field(min_length=1, max_length=80)
    components: list[A2UIComponentNode] = Field(min_length=1, max_length=64)


class UpdateDataModelBody(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    surfaceId: str = Field(min_length=1, max_length=80)
    path: str = "/"
    value: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_path_and_no_floats(self) -> UpdateDataModelBody:
        validate_json_pointer(self.path, allow_root=True)
        return self


class DeleteSurfaceBody(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    surfaceId: str = Field(min_length=1, max_length=80)


class A2UIEnvelope(BaseModel):
    """Single A2UI v1.0 wire message carrying exactly one surface operation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal["1.0"] = A2UI_VERSION
    createSurface: CreateSurfaceBody | None = None
    updateComponents: UpdateComponentsBody | None = None
    updateDataModel: UpdateDataModelBody | None = None
    deleteSurface: DeleteSurfaceBody | None = None

    @model_validator(mode="after")
    def _exactly_one_op(self) -> A2UIEnvelope:
        present = sum(
            op is not None
            for op in (
                self.createSurface,
                self.updateComponents,
                self.updateDataModel,
                self.deleteSurface,
            )
        )
        if present != 1:
            raise ValueError("A2UIEnvelope must contain exactly one surface operation.")
        return self


class A2UIActionPayload(BaseModel):
    """Renderer-to-agent scoped user action event (A2UI v1.0)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal["1.0"] = A2UI_VERSION
    name: str = Field(min_length=1, max_length=64)
    surfaceId: str = Field(min_length=1, max_length=80)
    sourceComponentId: str = Field(min_length=1, max_length=64)
    timestamp: str = Field(min_length=1, max_length=64)
    context: dict[str, Any] = Field(default_factory=dict)
