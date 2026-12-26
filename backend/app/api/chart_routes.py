"""Saved chart lines per symbol."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.db.chart_lines import ChartLine, ChartLineError, ChartLineStore, LineShape
from app.domain.models import Symbol

router = APIRouter(prefix="/api/v1/chart-lines", tags=["chart-lines"])

LineId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{8,64}$")]


class ChartLineSave(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol
    shape: LineShape
    label: str = Field(default="", max_length=80)


def get_chart_lines(request: Request) -> ChartLineStore:
    lines: ChartLineStore = request.app.state.chart_lines
    return lines


def parse_symbol(symbol: str) -> Symbol:
    """Read `KRX:005930` from a query string."""
    try:
        return Symbol.parse(symbol)
    except ValueError as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"Unknown symbol: {symbol!r}. Use KRX:005930."
        ) from exc


@router.get("", response_model=list[ChartLine])
async def list_chart_lines(
    symbol: Symbol = Depends(parse_symbol),  # noqa: B008
    lines: ChartLineStore = Depends(get_chart_lines),  # noqa: B008
) -> list[ChartLine]:
    return await lines.list_for(symbol)


@router.put("/{line_id}", response_model=ChartLine)
async def save_chart_line(
    line_id: LineId,
    body: ChartLineSave,
    lines: ChartLineStore = Depends(get_chart_lines),  # noqa: B008
) -> ChartLine:
    """Create or replace a line under an ID the caller made, so a retry cannot add a second one."""
    try:
        return await lines.save(line_id, body.symbol, body.shape, body.label)
    except ChartLineError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


@router.delete("/{line_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_chart_line(
    line_id: LineId,
    lines: ChartLineStore = Depends(get_chart_lines),  # noqa: B008
) -> None:
    if not await lines.delete(line_id):
        raise KeyError(f"Chart line not found: {line_id!r}")
