"""Typed Read-Only Agent Tool Registry for SignalLoom Copilot (B.1, G.6).

Safety invariants:
- ZERO imports from `app.brokers.*`, `app.engine.execution`, or `app.scheduler`.
- Every live market/account/radar/guru call enters via dependency-injected
  read-only async callbacks (`CopilotDataPorts`) constructed in `app/main.py`.
- All technical indicator calculations use exact `Decimal` arithmetic (`G.6`).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.db.store import StateStore
from app.domain.models import AccountSnapshot, Exchange, Quote, Symbol
from app.market.symbols import SymbolSearchItem, search_symbol_catalog_page
from app.workflow.models import OHLCVBar, WorkflowGraph

QuotePort = Callable[[Symbol], Awaitable[Quote | None]]
DailyBarsPort = Callable[[Symbol, int], Awaitable[tuple[tuple[OHLCVBar, ...], str]]]
AccountSnapshotPort = Callable[[], Awaitable[AccountSnapshot | None]]
RiskLimitsPort = Callable[[], Awaitable[dict[str, Any] | None]]
MarketRadarPort = Callable[[], Awaitable[dict[str, Any] | None]]
GuruListPort = Callable[[], list[dict[str, Any]]]
GuruHoldingsPort = Callable[[str], Awaitable[dict[str, Any] | None]]
SymbolResolverPort = Callable[[str, int], Awaitable[list[SymbolSearchItem]]]


@dataclass(frozen=True)
class CopilotDataPorts:
    """Strictly read-only data callbacks injected from app composition root."""

    get_quote: QuotePort | None = None
    get_daily_bars: DailyBarsPort | None = None
    get_account_snapshot: AccountSnapshotPort | None = None
    get_risk_limits: RiskLimitsPort | None = None
    get_market_radar: MarketRadarPort | None = None
    list_gurus: GuruListPort | None = None
    get_guru_holdings: GuruHoldingsPort | None = None
    resolve_symbols: SymbolResolverPort | None = None


class ToolCallTrace(BaseModel):
    """Serializable audit trace of one read-only tool invocation made by the agent."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tool: str
    label_ko: str
    label_en: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    ok: bool = True
    summary: str = ""
    latency_ms: int = 0


class ToolDefinition(BaseModel):
    """Machine-readable schema describing a tool exposed to the LLM and UI."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    label_ko: str
    label_en: str
    description: str
    parameters: dict[str, Any]


TOOL_DEFINITIONS: tuple[ToolDefinition, ...] = (
    ToolDefinition(
        name="search_symbol",
        label_ko="종목 검색",
        label_en="Symbol Search",
        description="Search KRX/US stocks & ETFs by Korean name, English name, or ticker (e.g. '고려아연', '삼성전자', 'NVDA'). Returns exact exchange and ticker.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Stock name or ticker query"},
                "limit": {"type": "integer", "default": 5},
            },
            "required": ["query"],
        },
    ),
    ToolDefinition(
        name="get_live_quote",
        label_ko="실시간 시세 조회",
        label_en="Live Quote",
        description="Fetch live current price, currency, volume, and UTC timestamp from the connected broker for an exact exchange + ticker.",
        parameters={
            "type": "object",
            "properties": {
                "exchange": {"type": "string", "enum": ["KRX", "NASDAQ", "NYSE", "AMEX"]},
                "ticker": {"type": "string", "description": "6-digit KRX code (e.g. '010130') or US ticker (e.g. 'NVDA')"},
            },
            "required": ["exchange", "ticker"],
        },
    ),
    ToolDefinition(
        name="get_technical_analysis",
        label_ko="일봉 기술적 지표 분석",
        label_en="Technical Indicators",
        description="Fetch daily OHLCV bars and compute exact Decimal RSI(14), SMA(5/20/60), 1d/5d/20d/60d returns, 60d high/low, drawdown from high, volume ratio, and trend alignment.",
        parameters={
            "type": "object",
            "properties": {
                "exchange": {"type": "string", "enum": ["KRX", "NASDAQ", "NYSE", "AMEX"]},
                "ticker": {"type": "string"},
                "lookback": {"type": "integer", "default": 60, "minimum": 20, "maximum": 180},
            },
            "required": ["exchange", "ticker"],
        },
    ),
    ToolDefinition(
        name="get_portfolio_summary",
        label_ko="내 계좌·보유종목 조회",
        label_en="Portfolio Summary",
        description="Read current account balances, available cash, total equity, and all held positions with avg cost, current price, unrealized PnL, and weight.",
        parameters={"type": "object", "properties": {}},
    ),
    ToolDefinition(
        name="get_risk_limits",
        label_ko="리스크 한도 조회",
        label_en="Risk Limits",
        description="Read active risk guardrails (max single-order notional KRW/USD, max symbol weight, max daily loss, max drawdown).",
        parameters={"type": "object", "properties": {}},
    ),
    ToolDefinition(
        name="list_workflows_and_schedules",
        label_ko="저장 전략·스케줄 조회",
        label_en="Workflows & Schedules",
        description="List all saved strategy workflows and active/paused execution schedules.",
        parameters={"type": "object", "properties": {}},
    ),
    ToolDefinition(
        name="get_recent_receipts",
        label_ko="최근 판단 영수증 조회",
        label_en="Decision Receipts",
        description="Read recent executed or rejected order decision receipts to diagnose rejections or review activity.",
        parameters={
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 8, "minimum": 1, "maximum": 20},
            },
        },
    ),
    ToolDefinition(
        name="get_market_radar",
        label_ko="시장 레이더 브리핑",
        label_en="Market Radar",
        description="Read the latest Market Radar briefing (market regime, key movers, sector signals).",
        parameters={"type": "object", "properties": {}},
    ),
    ToolDefinition(
        name="get_guru_holdings",
        label_ko="유명인 13F 포트폴리오",
        label_en="Guru 13F Holdings",
        description="List curated SEC 13F gurus (leave guru_id empty) or fetch top holdings for a specific guru_id (e.g. 'buffett', 'druckenmiller', 'cathie-wood').",
        parameters={
            "type": "object",
            "properties": {
                "guru_id": {"type": "string", "default": ""},
            },
        },
    ),
)

TOOL_DEF_BY_NAME: dict[str, ToolDefinition] = {t.name: t for t in TOOL_DEFINITIONS}


def _q2(val: Decimal) -> str:
    return str(val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _compute_sma(closes: list[Decimal], period: int) -> Decimal | None:
    if len(closes) < period or period <= 0:
        return None
    window = closes[-period:]
    return sum(window, Decimal("0")) / Decimal(period)


def _compute_rsi(closes: list[Decimal], period: int = 14) -> Decimal | None:
    if len(closes) < period + 1:
        return None
    gains: list[Decimal] = []
    losses: list[Decimal] = []
    for idx in range(1, len(closes)):
        delta = closes[idx] - closes[idx - 1]
        if delta > Decimal("0"):
            gains.append(delta)
            losses.append(Decimal("0"))
        else:
            gains.append(Decimal("0"))
            losses.append(-delta)

    avg_gain = sum(gains[:period], Decimal("0")) / Decimal(period)
    avg_loss = sum(losses[:period], Decimal("0")) / Decimal(period)
    for idx in range(period, len(gains)):
        avg_gain = (avg_gain * Decimal(period - 1) + gains[idx]) / Decimal(period)
        avg_loss = (avg_loss * Decimal(period - 1) + losses[idx]) / Decimal(period)

    if avg_loss == Decimal("0"):
        return Decimal("100") if avg_gain > Decimal("0") else Decimal("50")
    rs = avg_gain / avg_loss
    return Decimal("100") - (Decimal("100") / (Decimal("1") + rs))


def _pct_change(closes: list[Decimal], bars_ago: int) -> Decimal | None:
    if len(closes) <= bars_ago or bars_ago <= 0:
        return None
    base = closes[-(bars_ago + 1)]
    if base <= Decimal("0"):
        return None
    return ((closes[-1] - base) / base) * Decimal("100")


def compute_technical_snapshot(bars: tuple[OHLCVBar, ...], *, source: str) -> dict[str, Any]:
    """Compute exact-Decimal technical indicators from chronologically ordered daily bars."""
    ordered = sorted(bars, key=lambda b: b.timestamp_utc)
    if not ordered:
        return {"ok": False, "error": "No historical daily bars available."}

    closes = [b.close for b in ordered]
    highs = [b.high for b in ordered]
    lows = [b.low for b in ordered]
    latest = ordered[-1]

    sma5 = _compute_sma(closes, 5)
    sma20 = _compute_sma(closes, 20)
    sma60 = _compute_sma(closes, 60)
    rsi14 = _compute_rsi(closes, 14)

    period_high = max(highs)
    period_low = min(lows)
    drawdown_from_high = (
        ((latest.close - period_high) / period_high) * Decimal("100")
        if period_high > Decimal("0")
        else Decimal("0")
    )

    vol_window = [b.volume for b in ordered[-20:]]
    avg_vol_20 = (
        Decimal(sum(vol_window)) / Decimal(len(vol_window)) if vol_window else Decimal("0")
    )
    vol_ratio = (
        Decimal(latest.volume) / avg_vol_20 if avg_vol_20 > Decimal("0") else Decimal("0")
    )

    trend = "mixed"
    if sma5 is not None and sma20 is not None:
        if sma60 is not None:
            if latest.close > sma5 > sma20 > sma60:
                trend = "bullish_aligned"
            elif latest.close < sma5 < sma20 < sma60:
                trend = "bearish_aligned"
            elif latest.close > sma20:
                trend = "above_sma20"
            else:
                trend = "below_sma20"
        else:
            trend = "above_sma20" if latest.close > sma20 else "below_sma20"

    return {
        "ok": True,
        "symbol": latest.symbol.canonical,
        "source": source,
        "bars_count": len(ordered),
        "latest_bar_date_utc": latest.timestamp_utc.date().isoformat(),
        "latest_open": str(latest.open),
        "latest_high": str(latest.high),
        "latest_low": str(latest.low),
        "latest_close": str(latest.close),
        "latest_volume": latest.volume,
        "avg_volume_20d": str(int(avg_vol_20)),
        "volume_ratio_vs_20d": _q2(vol_ratio),
        "rsi_14": _q2(rsi14) if rsi14 is not None else None,
        "sma_5": _q2(sma5) if sma5 is not None else None,
        "sma_20": _q2(sma20) if sma20 is not None else None,
        "sma_60": _q2(sma60) if sma60 is not None else None,
        "return_1d_pct": _q2(r1) if (r1 := _pct_change(closes, 1)) is not None else None,
        "return_5d_pct": _q2(r5) if (r5 := _pct_change(closes, 5)) is not None else None,
        "return_20d_pct": _q2(r20) if (r20 := _pct_change(closes, 20)) is not None else None,
        "return_60d_pct": _q2(r60) if (r60 := _pct_change(closes, 60)) is not None else None,
        "period_high": str(period_high),
        "period_low": str(period_low),
        "from_period_high_pct": _q2(drawdown_from_high),
        "trend": trend,
    }


def _parse_symbol_args(args: dict[str, Any]) -> Symbol:
    raw_ex = str(args.get("exchange") or "").strip().upper()
    raw_tk = str(args.get("ticker") or "").strip().upper()
    if ":" in raw_tk and not raw_ex:
        return Symbol.parse(raw_tk)
    if not raw_ex:
        raw_ex = "KRX" if raw_tk.isdigit() and len(raw_tk) == 6 else "NASDAQ"
    return Symbol(exchange=Exchange(raw_ex), ticker=raw_tk)


class CopilotToolExecutor:
    """Executes validated read-only agent tools with timeouts and audit traces."""

    def __init__(self, *, store: StateStore, ports: CopilotDataPorts) -> None:
        self._store = store
        self._ports = ports

    async def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        timeout_seconds: float = 12.0,
    ) -> tuple[dict[str, Any], ToolCallTrace]:
        defn = TOOL_DEF_BY_NAME.get(tool_name)
        if defn is None:
            trace = ToolCallTrace(
                tool=tool_name,
                label_ko=tool_name,
                label_en=tool_name,
                arguments=arguments,
                ok=False,
                summary=f"Unknown tool: {tool_name}",
                latency_ms=0,
            )
            return ({"ok": False, "error": f"Unknown tool: {tool_name}"}, trace)

        started = time.monotonic()
        try:
            payload, summary = await asyncio.wait_for(
                self._dispatch(tool_name, arguments),
                timeout=timeout_seconds,
            )
            ok = bool(payload.get("ok", True))
        except TimeoutError:
            payload = {"ok": False, "error": f"Tool '{tool_name}' timed out."}
            summary = "timeout"
            ok = False
        except Exception as exc:
            payload = {"ok": False, "error": str(exc)[:200]}
            summary = str(exc)[:100]
            ok = False

        latency_ms = max(1, int((time.monotonic() - started) * 1000))
        trace = ToolCallTrace(
            tool=tool_name,
            label_ko=defn.label_ko,
            label_en=defn.label_en,
            arguments=arguments,
            ok=ok,
            summary=summary,
            latency_ms=latency_ms,
        )
        return (payload, trace)

    async def _dispatch(
        self,
        tool_name: str,
        args: dict[str, Any],
    ) -> tuple[dict[str, Any], str]:
        if tool_name == "search_symbol":
            query = str(args.get("query") or "").strip()
            limit = max(1, min(int(args.get("limit") or 5), 10))
            if not query:
                return ({"ok": False, "error": "query is required"}, "empty query")
            items, total, _more = search_symbol_catalog_page(query, limit=limit, offset=0)
            found: list[dict[str, Any]] = [
                {
                    "exchange": it.symbol.exchange.value,
                    "ticker": it.symbol.ticker,
                    "canonical": it.symbol.canonical,
                    "name_ko": it.name_ko,
                    "name_en": it.name_en,
                    "sector_ko": it.sector_ko,
                    "asset_type": it.asset_type,
                }
                for it in items
            ]
            # Fallback to live AI SymbolNLResolver when static catalog has no match (e.g. 고려아연)
            if not found and self._ports.resolve_symbols is not None:
                ai_items = await self._ports.resolve_symbols(query, limit)
                found = [
                    {
                        "exchange": it.symbol.exchange.value,
                        "ticker": it.symbol.ticker,
                        "canonical": it.symbol.canonical,
                        "name_ko": it.name_ko,
                        "name_en": it.name_en,
                        "sector_ko": it.sector_ko,
                        "asset_type": it.asset_type,
                    }
                    for it in ai_items
                ]
                total = len(found)
            top_lbl = found[0]["canonical"] if found else "no match"
            return (
                {"ok": bool(found), "query": query, "total": total, "items": found},
                f"{query} → {top_lbl}",
            )

        if tool_name == "get_live_quote":
            if self._ports.get_quote is None:
                return ({"ok": False, "error": "Live quote provider not configured."}, "unavailable")
            sym = _parse_symbol_args(args)
            quote = await self._ports.get_quote(sym)
            if quote is None:
                return ({"ok": False, "error": f"No live quote for {sym.canonical}."}, "no quote")
            price_str = (
                f"{int(quote.last_price):,}원"
                if quote.currency.value == "KRW"
                else f"${_q2(quote.last_price)}"
            )
            return (
                {
                    "ok": True,
                    "symbol": quote.symbol.canonical,
                    "last_price": str(quote.last_price),
                    "formatted_price": price_str,
                    "currency": quote.currency.value,
                    "volume": quote.volume,
                    "as_of_utc": quote.as_of_utc.isoformat(),
                },
                f"{sym.canonical} {price_str}",
            )

        if tool_name == "get_technical_analysis":
            if self._ports.get_daily_bars is None:
                return (
                    {"ok": False, "error": "Historical OHLCV bar provider not configured."},
                    "unavailable",
                )
            sym = _parse_symbol_args(args)
            lookback = max(20, min(int(args.get("lookback") or 60), 180))
            bars, source = await self._ports.get_daily_bars(sym, lookback)
            snap = compute_technical_snapshot(bars, source=source)
            summary = (
                f"{sym.canonical} RSI {snap.get('rsi_14') or '-'} · {snap.get('bars_count', 0)}일봉"
                if snap.get("ok")
                else f"{sym.canonical} no bars"
            )
            return (snap, summary)

        if tool_name == "get_portfolio_summary":
            if self._ports.get_account_snapshot is None:
                return ({"ok": False, "error": "Account snapshot provider not configured."}, "unavailable")
            acct_snap = await self._ports.get_account_snapshot()
            if acct_snap is None:
                return ({"ok": False, "error": "Could not load account snapshot."}, "unavailable")
            balances = [
                {
                    "currency": ccy.value,
                    "cash_available": str(bal.cash_available),
                    "total_equity": str(bal.total_equity),
                    "daily_pnl": str(bal.daily_pnl),
                    "drawdown_pct": _q2(bal.drawdown_pct * Decimal("100")),
                }
                for ccy, bal in acct_snap.balances.items()
            ]
            positions = []
            for pos in acct_snap.positions:
                bal = acct_snap.balances.get(pos.currency)
                weight_pct = (
                    _q2((pos.market_value / bal.total_equity) * Decimal("100"))
                    if bal is not None and bal.total_equity > Decimal("0")
                    else None
                )
                pnl_pct = (
                    _q2(((pos.last_price - pos.avg_cost) / pos.avg_cost) * Decimal("100"))
                    if pos.avg_cost > Decimal("0")
                    else None
                )
                positions.append(
                    {
                        "symbol": pos.symbol.canonical,
                        "quantity": str(pos.quantity),
                        "avg_cost": str(pos.avg_cost),
                        "last_price": str(pos.last_price),
                        "market_value": str(pos.market_value),
                        "unrealized_pnl": str(pos.unrealized_pnl),
                        "unrealized_pnl_pct": pnl_pct,
                        "weight_pct": weight_pct,
                        "currency": pos.currency.value,
                    }
                )
            return (
                {"ok": True, "balances": balances, "positions": positions},
                f"보유 {len(positions)}종목",
            )

        if tool_name == "get_risk_limits":
            if self._ports.get_risk_limits is None:
                return ({"ok": False, "error": "Risk limits service unavailable."}, "unavailable")
            limits = await self._ports.get_risk_limits()
            if limits is None:
                return ({"ok": False, "error": "Risk limits unavailable."}, "unavailable")
            return ({"ok": True, "limits": limits}, "리스크 한도 조회")

        if tool_name == "list_workflows_and_schedules":
            raw_wfs = await self._store.list_workflow_jsons(limit=30)
            workflows = []
            for raw in raw_wfs:
                wf = WorkflowGraph.model_validate_json(raw)
                workflows.append(
                    {
                        "id": wf.id,
                        "name": wf.name,
                        "execution_policy": wf.execution_policy.value,
                        "node_count": len(wf.nodes),
                    }
                )
            schedules = await self._store.list_schedules()
            sched_rows = [
                {
                    "schedule_id": str(s["schedule_id"]),
                    "workflow_id": str(s["workflow_id"]),
                    "name": str(s["name"]),
                    "enabled": bool(s["enabled"]),
                    "execution_policy": str(s["execution_policy"]),
                    "last_status": s.get("last_status"),
                }
                for s in schedules
            ]
            return (
                {"ok": True, "workflows": workflows, "schedules": sched_rows},
                f"전략 {len(workflows)} · 스케줄 {len(sched_rows)}",
            )

        if tool_name == "get_recent_receipts":
            limit = max(1, min(int(args.get("limit") or 8), 20))
            receipts = await self._store.list_receipts(limit=limit)
            rows = [
                {
                    "receipt_id": r.receipt_id,
                    "symbol": r.symbol.canonical if r.symbol is not None else None,
                    "outcome": r.outcome.value,
                    "reason": r.primary_reason_code.value,
                    "decided_at_utc": r.decided_at_utc.isoformat(),
                }
                for r in receipts
            ]
            return ({"ok": True, "receipts": rows}, f"영수증 {len(rows)}건")

        if tool_name == "get_market_radar":
            if self._ports.get_market_radar is None:
                return ({"ok": False, "error": "Market Radar unavailable."}, "unavailable")
            briefing = await self._ports.get_market_radar()
            if briefing is None:
                return ({"ok": False, "error": "No Market Radar briefing generated yet."}, "no briefing")
            return ({"ok": True, "briefing": briefing}, "레이더 브리핑 조회")

        if tool_name == "get_guru_holdings":
            guru_id = str(args.get("guru_id") or "").strip().lower()
            if not guru_id:
                if self._ports.list_gurus is None:
                    return ({"ok": False, "error": "Guru tracker unavailable."}, "unavailable")
                gurus = self._ports.list_gurus()
                return ({"ok": True, "gurus": gurus}, f"유명인 {len(gurus)}명 목록")
            if self._ports.get_guru_holdings is None:
                return ({"ok": False, "error": "Guru holdings unavailable."}, "unavailable")
            holdings = await self._ports.get_guru_holdings(guru_id)
            if holdings is None:
                return ({"ok": False, "error": f"Unknown guru_id: {guru_id}"}, "not found")
            return ({"ok": True, "guru": holdings}, f"{guru_id} 13F 조회")

        return ({"ok": False, "error": f"Unhandled tool: {tool_name}"}, "unhandled")
