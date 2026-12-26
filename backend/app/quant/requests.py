"""What a caller may ask of the quant API. Decimals arrive as strings; JSON floats are rejected."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from app.domain.models import Symbol
from app.quant.models import MAX_PLANE_SIDE
from app.workflow.models import WorkflowGraph
from app.workflow.universe_rank import UniverseRankConfig

MAX_SYMBOLS = 50
MAX_ENGINE_RUNS = 400
MAX_WALK_FORWARD_CELLS = 50
MAX_PREVIEW_SYMBOLS = 5


def _exact(value: object) -> object:
    if isinstance(value, str | int | Decimal) and not isinstance(value, bool):
        return value
    raise ValueError("send decimals as strings")


WireDecimal = Annotated[Decimal, BeforeValidator(_exact)]
# Tripled for the cost stress test, a rate must still fit FeeModel's 10% ceiling.
CostRate = Annotated[WireDecimal, Field(ge=0, le=Decimal("0.03"))]


class RequestModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class RunSettings(RequestModel):
    """Assumptions of a run. An omitted value is the product default, never a zero cost."""

    # Without a start, the run uses all stored history of up to ten years.
    start: date | None = None
    end: date | None = None
    # In the strategy's currency; 10,000,000 KRW or 10,000 USD when omitted.
    initial_cash: Annotated[WireDecimal, Field(gt=0, le=Decimal("1000000000000"))] | None = None
    commission_rate: CostRate | None = None
    slippage_rate: CostRate | None = None
    # Omitted: the statutory rate of each sale's date.
    sell_tax_rate: CostRate | None = None
    fill_timing: Literal["next_open", "same_close"] = "next_open"
    risk_free_annual: Annotated[WireDecimal, Field(ge=0, le=Decimal("0.2"))] = Decimal("0")
    seed: int = Field(default=0, ge=0, le=2**31 - 1)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.start is not None and self.end is not None and self.start >= self.end:
            raise ValueError("start must be before end.")
        return self


class StrategyRequest(RequestModel):
    """A saved strategy by ID, or an unsaved graph."""

    workflow_id: str | None = Field(default=None, min_length=1, max_length=64)
    workflow: WorkflowGraph | None = None
    settings: RunSettings = Field(default_factory=RunSettings)

    @model_validator(mode="after")
    def _one_strategy(self) -> Self:
        if (self.workflow_id is None) == (self.workflow is None):
            raise ValueError("Provide exactly one of 'workflow_id' or 'workflow'.")
        return self


class ParameterAxis(RequestModel):
    """One config field to vary. The current value is added when `values` leaves it out."""

    node_id: str = Field(min_length=1, max_length=64)
    field: str = Field(min_length=1, max_length=64)
    values: tuple[WireDecimal, ...] = Field(min_length=2, max_length=MAX_PLANE_SIDE)

    @model_validator(mode="after")
    def _distinct(self) -> Self:
        if len(set(self.values)) != len(self.values):
            raise ValueError("values must be distinct.")
        return self


class ValidationTask(StrategyRequest):
    kind: Literal["validation"]


class GridRequest(StrategyRequest):
    # Empty: the server varies the first one or two tunable settings by up to 40%.
    axes: tuple[ParameterAxis, ...] = Field(default=(), max_length=2)

    @model_validator(mode="after")
    def _distinct_axes(self) -> Self:
        if len({(axis.node_id, axis.field) for axis in self.axes}) != len(self.axes):
            raise ValueError("axes must name different settings.")
        return self


class ParameterPlaneTask(GridRequest):
    kind: Literal["parameter_plane"]


class WalkForwardTask(GridRequest):
    kind: Literal["walk_forward"]
    train_years: int = Field(default=3, ge=1, le=7)
    test_years: int = Field(default=1, ge=1, le=3)


QuantTask = Annotated[
    ValidationTask | ParameterPlaneTask | WalkForwardTask, Field(discriminator="kind")
]


class QuantJobRequest(RequestModel):
    task: QuantTask


class FormulaCheckRequest(RequestModel):
    expression: str = Field(max_length=5000)


class RankPreviewRequest(RequestModel):
    config: UniverseRankConfig
    # Rank as the node would on this exchange date; today when omitted.
    as_of: date | None = None


class PortfolioMember(RequestModel):
    """A symbol, or the equity curve of a finished validation job."""

    symbol: Symbol | None = None
    job_id: str | None = Field(default=None, min_length=1, max_length=64)
    weight: Annotated[WireDecimal, Field(gt=0, le=1)]

    @model_validator(mode="after")
    def _one_source(self) -> Self:
        if (self.symbol is None) == (self.job_id is None):
            raise ValueError("Provide exactly one of 'symbol' or 'job_id'.")
        return self


class PortfolioRequest(RequestModel):
    members: tuple[PortfolioMember, ...] = Field(min_length=1, max_length=20)
    start: date | None = None
    end: date | None = None
