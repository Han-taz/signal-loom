"""The schema that describes one tool to the model and to the UI."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict


class ToolDefinition(BaseModel):
    """Machine-readable schema describing a tool exposed to the LLM and UI."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    label_ko: str
    label_en: str
    description: str
    parameters: dict[str, Any]
