"""formula_condition node: a typed formula over one price series, emitted as a signal (B.1, G.6)."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domain.models import Symbol
from app.workflow.formula import BarColumns, evaluate, parse_formula
from app.workflow.models import NodeOutput, NodeSignal, SignalDirection, note_of_the_owner
from app.workflow.registry import NodeCategory, NodeContext, NodeInput, register_node

# Far above any session, so that a comparison with other days has its final answer.
_MORE_VOLUME = Decimal(10**6)
_COLUMNS = ("opens", "highs", "lows", "closes", "volumes")


class FormulaConditionConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source_node_id: str | None = Field(default=None, min_length=1, max_length=64)
    expression: str = Field(min_length=1, max_length=500)
    emit_direction: SignalDirection = SignalDirection.BULLISH
    else_direction: SignalDirection = SignalDirection.NEUTRAL
    rationale: str = Field(default="", max_length=500)

    @field_validator("expression")
    @classmethod
    def _parses(cls, value: str) -> str:
        parse_formula(value)
        return value


@register_node("formula_condition")
class FormulaConditionNode:
    """Evaluates a formula at the newest bar. Missing history or division by zero gives no signal."""

    node_type: ClassVar[str] = "formula_condition"
    title: ClassVar[str] = "Formula Condition"
    label_ko: ClassVar[str] = "수식 조건"
    label_en: ClassVar[str] = "Formula condition"
    inputs: ClassVar[tuple[NodeInput, ...]] = (
        NodeInput(port="source_node_id", accepts=("ohlcv_data",)),
    )
    numeric_outputs: ClassVar[tuple[str, ...]] = ()
    category: ClassVar[NodeCategory] = "signal"
    description: ClassVar[str] = (
        "Emits a signal when a formula is true at the newest bar, for example "
        "`close > sma(close, 50) and volume > 2 * sma(volume, 20)[1]`. The source's lookback must "
        "cover the formula's warm-up."
    )
    config_model: ClassVar[type[BaseModel]] = FormulaConditionConfig

    def __init__(self, config: FormulaConditionConfig) -> None:
        self._cfg = config
        self._formula = parse_formula(config.expression)

    async def run(self, ctx: NodeContext) -> NodeOutput:
        source = self._cfg.source_node_id or next(iter(sorted(ctx.inputs)), "")
        upstream = ctx.inputs.get(source, NodeOutput())
        symbol_raw = upstream.data.get("symbol")
        latest_close = upstream.data.get("latest_close")
        columns = [
            (upstream.data.get(f"settling_{name}") if self._formula.uses_all_history else None)
            or upstream.data.get(name)
            for name in _COLUMNS
        ]
        result: bool | None = None
        if isinstance(symbol_raw, str) and all(isinstance(column, list) for column in columns):
            needed = 0 if self._formula.uses_all_history else self._formula.warm_up
            bars = BarColumns(
                *([Decimal(str(value)) for value in (column or [])[-needed:]] for column in columns)
            )
            result = evaluate(self._formula, bars)
            if self._formula.reads_volume and upstream.data.get("last_bar_open") and len(bars):
                # Today's volume still grows. An answer that more volume could turn is no answer.
                grown = [*bars.volume[:-1], bars.volume[-1] * _MORE_VOLUME + _MORE_VOLUME]
                if evaluate(self._formula, replace(bars, volume=grown)) != result:
                    result = None
        data = {"symbol": symbol_raw, "latest_close": latest_close, "expression": self._formula.text}
        if result is None or not isinstance(symbol_raw, str):
            return NodeOutput(data={**data, "passed": False, "ready": False})

        direction = self._cfg.emit_direction if result else self._cfg.else_direction
        signal = NodeSignal(
            symbol=Symbol.parse(symbol_raw),
            direction=direction,
            strength=Decimal("1") if result else Decimal("0"),
            rationale=note_of_the_owner(self._cfg.rationale) or self._formula.text,
        )
        return NodeOutput(
            data={**data, "passed": result, "ready": True, "direction": direction.value},
            signals=(signal,),
        )
