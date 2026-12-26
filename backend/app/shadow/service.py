"""Shadow Arena service: isolated virtual ledgers, fair ticks, and graduation promotion."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import uuid
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Protocol, cast, runtime_checkable
from zoneinfo import ZoneInfo

import aiosqlite

from app.backtest.broker import BacktestBroker
from app.backtest.models import FeeModel
from app.db.store import StateStore
from app.domain.errors import (
    BrokerRejectedError,
    KillSwitchActiveError,
    RiskRejectedError,
)
from app.domain.models import (
    Currency,
    Exchange,
    MarketOrderSpec,
    OrderIntent,
    OrderSide,
    Position,
    RiskConfig,
    Symbol,
    TradingMode,
)
from app.domain.receipts import (
    DecisionOutcome,
    DecisionReceipt,
    EvidenceSnapshot,
    ExecutionChannel,
    ReasonCode,
)
from app.engine.execution import ExecutionEngine
from app.engine.market_hours import (
    exchange_trading_date,
    is_regular_market_open,
    session_close_utc,
)
from app.engine.risk import RiskManager
from app.notifications.base import AlertEvent, AlertSeverity, CompositeNotifier, Notifier
from app.notifications.wording import MODE_WORD
from app.scheduler.models import StrategySchedule
from app.shadow.gates import evaluate_graduation_gates
from app.shadow.hashing import compute_workflow_version_hash
from app.shadow.models import (
    BENCHMARK_WORKFLOW_ID,
    MAX_ACTIVE_STRATEGIES_PER_ARENA,
    CreateShadowArenaRequest,
    GraduationGatePolicy,
    PromoteShadowEntryRequest,
    PromoteShadowEntryResponse,
    ShadowArena,
    ShadowArenaStatus,
    ShadowEntryStatus,
    ShadowEntryView,
    ShadowEquityPoint,
    ShadowEvidenceSnapshot,
    ShadowFillRecord,
    ShadowLeaderboardResponse,
    TickShadowArenaResponse,
)
from app.workflow.llm import LLMClient
from app.workflow.models import (
    ExecutionPolicy,
    OHLCVBar,
    UIPosition,
    WorkflowEdgeSpec,
    WorkflowGraph,
    WorkflowNodeSpec,
)
from app.workflow.registry import validate_graph_nodes
from app.workflow.requirements import bars_needed, referenced_symbols
from app.workflow.runner import WorkflowRunner

ZERO = Decimal("0")
ONE = Decimal("1")
QUANT_4 = Decimal("0.0001")

_KR_TZ = ZoneInfo("Asia/Seoul")
_US_TZ = ZoneInfo("America/New_York")

SHADOW_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS shadow_arenas (
    arena_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    currency TEXT NOT NULL DEFAULT 'KRW',
    initial_cash_krw TEXT NOT NULL,
    initial_cash_usd TEXT NOT NULL,
    benchmark_symbol TEXT,
    tick_interval_seconds INTEGER NOT NULL DEFAULT 300,
    policy_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    last_tick_at_utc TEXT,
    last_tick_id TEXT,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shadow_entries (
    entry_id TEXT PRIMARY KEY,
    arena_id TEXT NOT NULL,
    workflow_id TEXT NOT NULL,
    workflow_name TEXT NOT NULL,
    is_benchmark INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    enrolled_graph_hash TEXT NOT NULL,
    cash_krw TEXT NOT NULL,
    cash_usd TEXT NOT NULL,
    peak_equity_krw TEXT NOT NULL,
    peak_equity_usd TEXT NOT NULL,
    daily_pnl_krw TEXT NOT NULL DEFAULT '0',
    daily_pnl_usd TEXT NOT NULL DEFAULT '0',
    last_trading_day TEXT,
    max_drawdown_pct TEXT NOT NULL DEFAULT '0',
    order_seq INTEGER NOT NULL DEFAULT 0,
    halt_count INTEGER NOT NULL DEFAULT 0,
    graduation_notified INTEGER NOT NULL DEFAULT 0,
    drift_notified INTEGER NOT NULL DEFAULT 0,
    promoted_schedule_id TEXT,
    enrolled_at_utc TEXT NOT NULL,
    graduated_at_utc TEXT,
    promoted_at_utc TEXT,
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_shadow_entries_arena
    ON shadow_entries (arena_id, is_benchmark, status);

CREATE TABLE IF NOT EXISTS shadow_positions (
    entry_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    quantity TEXT NOT NULL,
    avg_cost TEXT NOT NULL,
    last_price TEXT NOT NULL,
    currency TEXT NOT NULL,
    high_watermark TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    PRIMARY KEY (entry_id, symbol)
);

CREATE TABLE IF NOT EXISTS shadow_fills (
    fill_id TEXT PRIMARY KEY,
    entry_id TEXT NOT NULL,
    arena_id TEXT NOT NULL,
    tick_id TEXT NOT NULL,
    broker_order_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    quantity TEXT NOT NULL,
    fill_price TEXT NOT NULL,
    commission TEXT NOT NULL,
    tax TEXT NOT NULL,
    slippage_cost TEXT NOT NULL,
    realized_pnl TEXT,
    filled_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_shadow_fills_entry
    ON shadow_fills (entry_id, filled_at_utc DESC);

CREATE INDEX IF NOT EXISTS idx_shadow_fills_arena
    ON shadow_fills (arena_id, filled_at_utc DESC);

CREATE TABLE IF NOT EXISTS shadow_evidence_snapshots (
    tick_id TEXT PRIMARY KEY,
    arena_id TEXT NOT NULL,
    evidence_hash TEXT NOT NULL,
    as_of_utc TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_shadow_evidence_arena
    ON shadow_evidence_snapshots (arena_id, as_of_utc DESC);

CREATE TABLE IF NOT EXISTS shadow_equity_snapshots (
    entry_id TEXT NOT NULL,
    tick_id TEXT NOT NULL,
    arena_id TEXT NOT NULL,
    trading_date TEXT NOT NULL,
    timestamp_utc TEXT NOT NULL,
    equity_krw TEXT NOT NULL,
    equity_usd TEXT NOT NULL,
    cash_krw TEXT NOT NULL,
    cash_usd TEXT NOT NULL,
    drawdown_pct TEXT NOT NULL,
    net_return_pct TEXT NOT NULL,
    PRIMARY KEY (entry_id, tick_id)
);

CREATE INDEX IF NOT EXISTS idx_shadow_equity_entry_ts
    ON shadow_equity_snapshots (entry_id, timestamp_utc ASC);
"""


class ShadowNotFoundError(KeyError):
    """Raised when a Shadow Arena, entry, or workflow does not exist (HTTP 404)."""


class ShadowConflictError(Exception):
    """Raised when a Shadow Arena state invariant blocks an action (HTTP 409)."""

    code = "shadow_conflict"

    def __init__(self, message: str, *, code: str = "shadow_conflict") -> None:
        super().__init__(message)
        self.code = code


class ShadowValidationError(ValueError):
    """Raised when a Shadow Arena request fails safety validation (HTTP 422)."""

    code = "shadow_validation_error"

    def __init__(self, message: str, *, code: str = "shadow_validation_error") -> None:
        super().__init__(message)
        self.code = code


@runtime_checkable
class ReadOnlyMarketDataSource(Protocol):
    """Narrow read-only market data protocol for Shadow Arena (zero broker order methods)."""

    async def get_bars(
        self,
        symbol: Symbol,
        *,
        as_of_utc: datetime,
        limit: int,
    ) -> tuple[OHLCVBar, ...]: ...


class _FrozenTickMarketData:
    """Immutable per-tick OHLCV snapshot shared identically by all contestants."""

    def __init__(self, bars_by_symbol: dict[Symbol, tuple[OHLCVBar, ...]]) -> None:
        self._bars = bars_by_symbol

    async def get_bars(
        self,
        symbol: Symbol,
        *,
        as_of_utc: datetime,
        limit: int,
    ) -> tuple[OHLCVBar, ...]:
        cutoff = as_of_utc.astimezone(UTC)
        series = self._bars.get(symbol, ())
        visible = [bar for bar in series if bar.timestamp_utc <= cutoff]
        if limit <= 0:
            return ()
        return tuple(visible[-limit:])


def _q4(value: Decimal) -> Decimal:
    return value.quantize(QUANT_4, rounding=ROUND_HALF_UP)


def _exchange_trading_date(currency: Currency, ts_utc: datetime) -> str:
    tz = _KR_TZ if currency == Currency.KRW else _US_TZ
    return ts_utc.astimezone(tz).date().isoformat()


def _symbol_trading_date(symbol: Symbol, ts_utc: datetime) -> str:
    tz = _KR_TZ if symbol.exchange.is_domestic_kr else _US_TZ
    return ts_utc.astimezone(tz).date().isoformat()


def _extract_symbols_and_lookback(graph: WorkflowGraph) -> tuple[set[Symbol], int]:
    lookbacks = [
        min(raw, 500)
        for node in graph.nodes
        if isinstance(raw := node.config.get("lookback"), int)
    ]
    # An invalid graph still ticks, so that its entry reports the node error.
    with contextlib.suppress(ValueError, LookupError):
        lookbacks.extend(bars_needed(graph).values())
    return set(referenced_symbols(graph)), max(60, *lookbacks) if lookbacks else 60


def _compute_evidence_hash(
    tick_id: str,
    as_of_utc: datetime,
    bars_by_symbol: dict[Symbol, tuple[OHLCVBar, ...]],
) -> str:
    summary: dict[str, object] = {
        "tick_id": tick_id,
        "as_of_utc": as_of_utc.astimezone(UTC).isoformat(),
        "symbols": {
            sym.canonical: [
                {
                    "ts": bar.timestamp_utc.astimezone(UTC).isoformat(),
                    "o": str(bar.open),
                    "h": str(bar.high),
                    "l": str(bar.low),
                    "c": str(bar.close),
                    "v": bar.volume,
                }
                for bar in bars[-5:]
            ]
            for sym, bars in sorted(bars_by_symbol.items(), key=lambda kv: kv[0].canonical)
        },
    }
    encoded = json.dumps(summary, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _compute_net_return_pct(
    *,
    currency: Currency,
    initial_cash_krw: Decimal,
    initial_cash_usd: Decimal,
    equity_krw: Decimal,
    equity_usd: Decimal,
) -> Decimal:
    initial = initial_cash_krw if currency == Currency.KRW else initial_cash_usd
    current = equity_krw if currency == Currency.KRW else equity_usd
    if initial <= ZERO:
        return ZERO
    return _q4((current - initial) / initial)


def _compute_drawdown_pct(
    *,
    currency: Currency,
    peak_equity_krw: Decimal,
    peak_equity_usd: Decimal,
    equity_krw: Decimal,
    equity_usd: Decimal,
) -> Decimal:
    peak = peak_equity_krw if currency == Currency.KRW else peak_equity_usd
    current = equity_krw if currency == Currency.KRW else equity_usd
    if peak <= ZERO or current >= peak:
        return ZERO
    return _q4((peak - current) / peak)


def _compute_benchmark_buy_qty(
    *,
    available_cash: Decimal,
    close_price: Decimal,
    fees: FeeModel,
) -> Decimal:
    if available_cash <= ZERO or close_price <= ZERO:
        return ZERO
    slipped_price = _q4(close_price * (ONE + fees.slippage_rate))
    unit_cost = slipped_price * (ONE + fees.commission_rate)
    if unit_cost <= ZERO:
        return ZERO
    qty_int = int(available_cash // unit_cost)
    while qty_int > 0:
        qty_dec = Decimal(qty_int)
        notional = slipped_price * qty_dec
        commission = _q4(notional * fees.commission_rate)
        if notional + commission <= available_cash:
            return qty_dec
        qty_int -= 1
    return ZERO


def _build_starter_samsung_workflows() -> tuple[WorkflowGraph, ...]:
    """Build 3 canonical Samsung Electronics (KRX:005930) strategies for 1-click starter race."""
    samsung = {"exchange": "KRX", "ticker": "005930"}

    sma_cross = WorkflowGraph(
        id="shadow-starter-sma-cross",
        name="삼성전자 골든크로스 (SMA 5/20)",
        description="5일 이동평균선이 20일 이동평균선 위에 있을 때 비중 80%로 매수하고 이탈 시 청산합니다.",
        execution_policy=ExecutionPolicy.APPROVAL_REQUIRED,
        nodes=(
            WorkflowNodeSpec(
                id="data",
                type="ohlcv_data",
                config={"symbol": samsung, "lookback": 60},
                ui_position=UIPosition(x=40, y=120),
            ),
            WorkflowNodeSpec(
                id="sma_fast",
                type="indicator",
                config={"source_node_id": "data", "indicator": "sma", "period": 5},
                ui_position=UIPosition(x=260, y=40),
            ),
            WorkflowNodeSpec(
                id="sma_slow",
                type="indicator",
                config={"source_node_id": "data", "indicator": "sma", "period": 20},
                ui_position=UIPosition(x=260, y=200),
            ),
            WorkflowNodeSpec(
                id="cond",
                type="condition_filter",
                config={
                    "left_node_id": "sma_fast",
                    "operator": "gt",
                    "right_node_id": "sma_slow",
                    "emit_direction": "bullish",
                    "else_direction": "bearish",
                    "rationale": "SMA5 > SMA20 추세 진입",
                },
                ui_position=UIPosition(x=500, y=120),
            ),
            WorkflowNodeSpec(
                id="sizer",
                type="position_sizer",
                config={
                    "signal_node_id": "cond",
                    "sizing_mode": "percent_of_equity",
                    "equity_fraction": "0.80",
                    "exit_on_bearish": True,
                    "own_shares_only": True,
                },
                ui_position=UIPosition(x=740, y=120),
            ),
            WorkflowNodeSpec(
                id="order",
                type="order_intent",
                config={"source_node_id": "sizer", "order_kind": "market"},
                ui_position=UIPosition(x=980, y=120),
            ),
        ),
        edges=(
            WorkflowEdgeSpec(id="e1", source="data", target="sma_fast"),
            WorkflowEdgeSpec(id="e2", source="data", target="sma_slow"),
            WorkflowEdgeSpec(id="e3", source="sma_fast", target="cond"),
            WorkflowEdgeSpec(id="e4", source="sma_slow", target="cond"),
            WorkflowEdgeSpec(id="e5", source="cond", target="sizer"),
            WorkflowEdgeSpec(id="e6", source="sizer", target="order"),
        ),
    )

    rsi_dip = WorkflowGraph(
        id="shadow-starter-rsi-dip",
        name="삼성전자 RSI 과매도 반등",
        description="RSI(14)가 45 미만일 때 저가 분할 진입하고 과열 구간에서 정리합니다.",
        execution_policy=ExecutionPolicy.APPROVAL_REQUIRED,
        nodes=(
            WorkflowNodeSpec(
                id="data",
                type="ohlcv_data",
                config={"symbol": samsung, "lookback": 60},
                ui_position=UIPosition(x=40, y=120),
            ),
            WorkflowNodeSpec(
                id="rsi",
                type="indicator",
                config={"source_node_id": "data", "indicator": "rsi", "period": 14},
                ui_position=UIPosition(x=280, y=120),
            ),
            WorkflowNodeSpec(
                id="cond",
                type="condition_filter",
                config={
                    "left_node_id": "rsi",
                    "operator": "lt",
                    "threshold": "45",
                    "emit_direction": "bullish",
                    "else_direction": "bearish",
                    "rationale": "RSI(14) < 45 과매도 진입",
                },
                ui_position=UIPosition(x=520, y=120),
            ),
            WorkflowNodeSpec(
                id="sizer",
                type="position_sizer",
                config={
                    "signal_node_id": "cond",
                    "sizing_mode": "percent_of_equity",
                    "equity_fraction": "0.60",
                    "exit_on_bearish": True,
                    "own_shares_only": True,
                },
                ui_position=UIPosition(x=760, y=120),
            ),
            WorkflowNodeSpec(
                id="order",
                type="order_intent",
                config={"source_node_id": "sizer", "order_kind": "market"},
                ui_position=UIPosition(x=1000, y=120),
            ),
        ),
        edges=(
            WorkflowEdgeSpec(id="e1", source="data", target="rsi"),
            WorkflowEdgeSpec(id="e2", source="rsi", target="cond"),
            WorkflowEdgeSpec(id="e3", source="cond", target="sizer"),
            WorkflowEdgeSpec(id="e4", source="sizer", target="order"),
        ),
    )

    momentum = WorkflowGraph(
        id="shadow-starter-momentum",
        name="삼성전자 20일 모멘텀 추세",
        description="20일 수익률 모멘텀이 양수(+)일 때 추세를 추종하고 음수 전환 시 현금화합니다.",
        execution_policy=ExecutionPolicy.APPROVAL_REQUIRED,
        nodes=(
            WorkflowNodeSpec(
                id="data",
                type="ohlcv_data",
                config={"symbol": samsung, "lookback": 60},
                ui_position=UIPosition(x=40, y=120),
            ),
            WorkflowNodeSpec(
                id="mom",
                type="indicator",
                config={"source_node_id": "data", "indicator": "momentum_pct", "period": 20},
                ui_position=UIPosition(x=280, y=120),
            ),
            WorkflowNodeSpec(
                id="cond",
                type="condition_filter",
                config={
                    "left_node_id": "mom",
                    "operator": "gt",
                    "threshold": "0",
                    "emit_direction": "bullish",
                    "else_direction": "bearish",
                    "rationale": "20일 모멘텀 > 0 추세 추종",
                },
                ui_position=UIPosition(x=520, y=120),
            ),
            WorkflowNodeSpec(
                id="sizer",
                type="position_sizer",
                config={
                    "signal_node_id": "cond",
                    "sizing_mode": "percent_of_equity",
                    "equity_fraction": "0.70",
                    "exit_on_bearish": True,
                    "own_shares_only": True,
                },
                ui_position=UIPosition(x=760, y=120),
            ),
            WorkflowNodeSpec(
                id="order",
                type="order_intent",
                config={"source_node_id": "sizer", "order_kind": "market"},
                ui_position=UIPosition(x=1000, y=120),
            ),
        ),
        edges=(
            WorkflowEdgeSpec(id="e1", source="data", target="mom"),
            WorkflowEdgeSpec(id="e2", source="mom", target="cond"),
            WorkflowEdgeSpec(id="e3", source="cond", target="sizer"),
            WorkflowEdgeSpec(id="e4", source="sizer", target="order"),
        ),
    )

    return (sma_cross, rsi_dip, momentum)


async def ensure_shadow_schema(store: StateStore) -> None:
    """Create all Shadow Arena SQLite tables and indexes idempotently."""
    conn = store._require_conn()
    await conn.executescript(SHADOW_SCHEMA_SQL)
    await conn.commit()


class ShadowArenaService:
    """Isolated virtual strategy arena with fair frozen ticks and graduation promotion."""

    def __init__(
        self,
        *,
        store: StateStore,
        market_data: ReadOnlyMarketDataSource,
        notifier: Notifier | None = None,
        runner: WorkflowRunner | None = None,
        llm: LLMClient | None = None,
        trading_mode: TradingMode = TradingMode.PAPER,
    ) -> None:
        self._store = store
        self._market_data = market_data
        self._notifier: Notifier = notifier or CompositeNotifier()
        self._runner = runner or WorkflowRunner(node_timeout_seconds=Decimal("10"))
        self._llm = llm
        self._trading_mode = trading_mode
        self._arena_locks: dict[str, asyncio.Lock] = {}
        self._schema_ready = False

    async def _ensure_ready(self) -> aiosqlite.Connection:
        if not self._schema_ready:
            await ensure_shadow_schema(self._store)
            self._schema_ready = True
        return self._store._require_conn()

    def _lock_for(self, arena_id: str) -> asyncio.Lock:
        lock = self._arena_locks.get(arena_id)
        if lock is None:
            lock = asyncio.Lock()
            self._arena_locks[arena_id] = lock
        return lock

    # ------------------------------------------------------------------
    # Arena lifecycle
    # ------------------------------------------------------------------

    async def list_arenas(self, *, limit: int = 50) -> list[ShadowArena]:
        conn = await self._ensure_ready()
        async with conn.execute(
            "SELECT * FROM shadow_arenas ORDER BY updated_at_utc DESC LIMIT ?",
            (limit,),
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_arena(row) for row in rows]

    async def get_arena(self, arena_id: str) -> ShadowArena:
        conn = await self._ensure_ready()
        async with conn.execute(
            "SELECT * FROM shadow_arenas WHERE arena_id = ?",
            (arena_id,),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            raise ShadowNotFoundError(f"Shadow arena not found: {arena_id!r}")
        return _row_to_arena(row)

    async def create_arena(
        self,
        req: CreateShadowArenaRequest,
        *,
        now_utc: datetime | None = None,
    ) -> ShadowLeaderboardResponse:
        if req.starter_preset == "kr_samsung_race":
            return await self.create_starter_kr_arena(
                arena_id=req.arena_id,
                name=req.name if req.name != "Shadow Arena" else "삼성전자 3파전 스타터 아레나",
                policy=req.policy,
                initial_cash_krw=req.initial_cash_krw,
                tick_interval_seconds=req.tick_interval_seconds,
                now_utc=now_utc,
            )

        conn = await self._ensure_ready()
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        arena_id = req.arena_id or f"arena-{uuid.uuid4().hex[:12]}"
        now_iso = now.isoformat()

        async with conn.execute(
            "SELECT 1 FROM shadow_arenas WHERE arena_id = ?",
            (arena_id,),
        ) as cur:
            if await cur.fetchone() is not None:
                raise ShadowConflictError(
                    f"Shadow arena {arena_id!r} already exists.",
                    code="arena_already_exists",
                )

        if len(req.workflow_ids) > MAX_ACTIVE_STRATEGIES_PER_ARENA:
            raise ShadowConflictError(
                f"At most {MAX_ACTIVE_STRATEGIES_PER_ARENA} active strategies allowed per arena.",
                code="max_strategies_exceeded",
            )

        benchmark_entry_id = f"bench-{arena_id[:20]}-{uuid.uuid4().hex[:8]}"
        try:
            await conn.execute(
                """
                INSERT INTO shadow_arenas (
                    arena_id, name, description, currency,
                    initial_cash_krw, initial_cash_usd, benchmark_symbol,
                    tick_interval_seconds, policy_json, status,
                    created_at_utc, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                """,
                (
                    arena_id,
                    req.name,
                    req.description,
                    req.currency.value,
                    str(req.initial_cash_krw),
                    str(req.initial_cash_usd),
                    req.benchmark_symbol.canonical if req.benchmark_symbol is not None else None,
                    req.tick_interval_seconds,
                    req.policy.model_dump_json(),
                    now_iso,
                    now_iso,
                ),
            )
            await conn.execute(
                """
                INSERT INTO shadow_entries (
                    entry_id, arena_id, workflow_id, workflow_name, is_benchmark,
                    status, enrolled_graph_hash,
                    cash_krw, cash_usd, peak_equity_krw, peak_equity_usd,
                    daily_pnl_krw, daily_pnl_usd, max_drawdown_pct,
                    order_seq, halt_count, graduation_notified, drift_notified,
                    enrolled_at_utc, updated_at_utc
                ) VALUES (?, ?, ?, ?, 1, 'active', ?, ?, ?, ?, ?, '0', '0', '0', 0, 0, 0, 0, ?, ?)
                """,
                (
                    benchmark_entry_id,
                    arena_id,
                    BENCHMARK_WORKFLOW_ID,
                    "단순보유 (Buy & Hold)",
                    "benchmark-buy-and-hold-v1",
                    str(req.initial_cash_krw),
                    str(req.initial_cash_usd),
                    str(req.initial_cash_krw),
                    str(req.initial_cash_usd),
                    now_iso,
                    now_iso,
                ),
            )
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise

        for wf_id in req.workflow_ids:
            await self.enroll_workflow(arena_id, wf_id, now_utc=now)

        return await self.get_leaderboard(arena_id)

    async def create_starter_kr_arena(
        self,
        *,
        arena_id: str | None = None,
        name: str = "삼성전자 3파전 스타터 아레나",
        policy: GraduationGatePolicy | None = None,
        initial_cash_krw: Decimal = Decimal("10000000"),
        tick_interval_seconds: int = 300,
        now_utc: datetime | None = None,
    ) -> ShadowLeaderboardResponse:
        """Create a 1-click 3-strategy Samsung Electronics (KRX:005930) race arena."""
        await self._ensure_ready()
        starter_graphs = _build_starter_samsung_workflows()
        workflow_ids: list[str] = []
        for graph in starter_graphs:
            validate_graph_nodes(graph)
            existing = await self._store.get_workflow_json(graph.id)
            if existing is None:
                await self._store.save_workflow(
                    workflow_id=graph.id,
                    name=graph.name,
                    schema_version=graph.schema_version,
                    graph_json=graph.model_dump_json(),
                )
            workflow_ids.append(graph.id)

        req = CreateShadowArenaRequest(
            arena_id=arena_id,
            name=name,
            description="삼성전자(005930) 단일 종목에서 3개 대표 전략과 단순보유 기준선을 동일 시세로 대결합니다.",
            currency=Currency.KRW,
            initial_cash_krw=initial_cash_krw,
            initial_cash_usd=Decimal("0"),
            benchmark_symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
            tick_interval_seconds=tick_interval_seconds,
            policy=policy or GraduationGatePolicy(),
            workflow_ids=tuple(workflow_ids),
        )
        return await self.create_arena(req, now_utc=now_utc)

    # ------------------------------------------------------------------
    # Entry enrollment, withdrawal, and fork
    # ------------------------------------------------------------------

    async def enroll_workflow(
        self,
        arena_id: str,
        workflow_id: str,
        *,
        now_utc: datetime | None = None,
    ) -> ShadowEntryView:
        conn = await self._ensure_ready()
        arena = await self.get_arena(arena_id)
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)

        raw_wf = await self._store.get_workflow_json(workflow_id)
        if raw_wf is None:
            raise ShadowNotFoundError(f"Workflow not found: {workflow_id!r}")
        graph = WorkflowGraph.model_validate_json(raw_wf)
        validate_graph_nodes(graph)
        version_hash = compute_workflow_version_hash(graph)

        async with conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM shadow_entries
            WHERE arena_id = ?
              AND is_benchmark = 0
              AND status IN ('active', 'graduated')
            """,
            (arena_id,),
        ) as cur:
            row = await cur.fetchone()
            active_count = int(row["cnt"]) if row is not None else 0

        if active_count >= MAX_ACTIVE_STRATEGIES_PER_ARENA:
            raise ShadowConflictError(
                f"Shadow arena {arena_id!r} already has {MAX_ACTIVE_STRATEGIES_PER_ARENA} active strategies.",
                code="max_strategies_exceeded",
            )

        async with conn.execute(
            """
            SELECT 1 FROM shadow_entries
            WHERE arena_id = ?
              AND workflow_id = ?
              AND is_benchmark = 0
              AND status IN ('active', 'graduated')
            """,
            (arena_id, workflow_id),
        ) as cur:
            if await cur.fetchone() is not None:
                raise ShadowConflictError(
                    f"Workflow {workflow_id!r} is already enrolled in arena {arena_id!r}.",
                    code="workflow_already_enrolled",
                )

        entry_id = f"entry-{uuid.uuid4().hex[:12]}"
        now_iso = now.isoformat()
        await conn.execute(
            """
            INSERT INTO shadow_entries (
                entry_id, arena_id, workflow_id, workflow_name, is_benchmark,
                status, enrolled_graph_hash,
                cash_krw, cash_usd, peak_equity_krw, peak_equity_usd,
                daily_pnl_krw, daily_pnl_usd, max_drawdown_pct,
                order_seq, halt_count, graduation_notified, drift_notified,
                enrolled_at_utc, updated_at_utc
            ) VALUES (?, ?, ?, ?, 0, 'active', ?, ?, ?, ?, ?, '0', '0', '0', 0, 0, 0, 0, ?, ?)
            """,
            (
                entry_id,
                arena.arena_id,
                graph.id,
                graph.name,
                version_hash,
                str(arena.initial_cash_krw),
                str(arena.initial_cash_usd),
                str(arena.initial_cash_krw),
                str(arena.initial_cash_usd),
                now_iso,
                now_iso,
            ),
        )
        await conn.commit()
        return await self.get_entry_view(entry_id)

    async def withdraw_entry(
        self,
        entry_id: str,
        *,
        now_utc: datetime | None = None,
    ) -> ShadowEntryView:
        conn = await self._ensure_ready()
        row = await self._fetch_entry_row(entry_id)
        if int(row["is_benchmark"]) == 1:
            raise ShadowConflictError(
                "Buy & Hold benchmark baseline cannot be withdrawn.",
                code="benchmark_locked",
            )
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        await conn.execute(
            """
            UPDATE shadow_entries
            SET status = 'withdrawn', updated_at_utc = ?
            WHERE entry_id = ?
            """,
            (now.isoformat(), entry_id),
        )
        await conn.commit()
        return await self.get_entry_view(entry_id)

    async def fork_entry(
        self,
        entry_id: str,
        *,
        now_utc: datetime | None = None,
    ) -> ShadowEntryView:
        """Create a fresh day-0 Shadow entry pinned to the workflow's latest graph hash."""
        conn = await self._ensure_ready()
        row = await self._fetch_entry_row(entry_id)
        if int(row["is_benchmark"]) == 1:
            raise ShadowConflictError(
                "Buy & Hold benchmark baseline cannot be forked.",
                code="benchmark_locked",
            )
        arena_id = str(row["arena_id"])
        workflow_id = str(row["workflow_id"])
        old_status = str(row["status"])
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)

        # Retire the previous entry if it is still occupying an active/graduated slot
        if old_status in {"active", "graduated"}:
            await conn.execute(
                """
                UPDATE shadow_entries
                SET status = 'withdrawn', updated_at_utc = ?
                WHERE entry_id = ?
                """,
                (now.isoformat(), entry_id),
            )
            await conn.commit()

        return await self.enroll_workflow(arena_id, workflow_id, now_utc=now)

    # ------------------------------------------------------------------
    # Isolated Fair Tick Execution
    # ------------------------------------------------------------------

    async def tick_arena(
        self,
        arena_id: str,
        *,
        now_utc: datetime | None = None,
        force_market_hours: bool = False,
    ) -> TickShadowArenaResponse:
        """Execute one deterministic, idempotent, frozen-evidence tick for an arena."""
        await self._ensure_ready()
        lock = self._lock_for(arena_id)
        async with lock:
            return await self._tick_arena_locked(
                arena_id,
                now_utc=now_utc,
                force_market_hours=force_market_hours,
            )

    async def _tick_arena_locked(
        self,
        arena_id: str,
        *,
        now_utc: datetime | None,
        force_market_hours: bool,
    ) -> TickShadowArenaResponse:
        conn = await self._ensure_ready()
        arena = await self.get_arena(arena_id)
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)

        bucket_epoch = (int(now.timestamp()) // arena.tick_interval_seconds) * arena.tick_interval_seconds
        tick_id = f"tick-{arena.arena_id}-{bucket_epoch}"

        # 1. Deterministic tick bucket idempotency
        async with conn.execute(
            "SELECT evidence_hash FROM shadow_evidence_snapshots WHERE tick_id = ?",
            (tick_id,),
        ) as cur:
            existing_tick = await cur.fetchone()
        if existing_tick is not None:
            return TickShadowArenaResponse(
                arena_id=arena.arena_id,
                tick_id=tick_id,
                as_of_utc=now,
                skipped_idempotent=True,
                evidence_hash=str(existing_tick["evidence_hash"]),
                entries_processed=0,
                fills_recorded=0,
            )

        # 2. Load non-withdrawn entries
        async with conn.execute(
            """
            SELECT * FROM shadow_entries
            WHERE arena_id = ? AND status != 'withdrawn'
            ORDER BY is_benchmark DESC, enrolled_at_utc ASC
            """,
            (arena.arena_id,),
        ) as cur:
            entry_rows = list(await cur.fetchall())

        # 3. Validate live workflow hashes & detect version drift before fetching quotes
        runnable_graphs: dict[str, WorkflowGraph] = {}
        invalidated_ids: list[str] = []
        union_symbols: set[Symbol] = set()
        if arena.benchmark_symbol is not None:
            union_symbols.add(arena.benchmark_symbol)
        required_lookback = 60

        for row in entry_rows:
            entry_id = str(row["entry_id"])
            is_benchmark = int(row["is_benchmark"]) == 1
            status = str(row["status"])
            if is_benchmark:
                continue
            if status in {"invalidated_edited", "promoted"}:
                continue

            wf_id = str(row["workflow_id"])
            raw_wf = await self._store.get_workflow_json(wf_id)
            drift_detected = False
            live_graph: WorkflowGraph | None = None
            if raw_wf is None:
                drift_detected = True
            else:
                live_graph = WorkflowGraph.model_validate_json(raw_wf)
                live_hash = compute_workflow_version_hash(live_graph)
                if live_hash != str(row["enrolled_graph_hash"]):
                    drift_detected = True

            if drift_detected:
                already_notified = int(row["drift_notified"]) == 1
                await conn.execute(
                    """
                    UPDATE shadow_entries
                    SET status = 'invalidated_edited',
                        drift_notified = 1,
                        updated_at_utc = ?
                    WHERE entry_id = ?
                    """,
                    (now.isoformat(), entry_id),
                )
                await conn.commit()
                invalidated_ids.append(entry_id)
                if not already_notified:
                    await self._notifier.send(
                        AlertEvent(
                            kind="shadow_version_drift",
                            severity=AlertSeverity.WARNING,
                            title=f"모의 경주: 규칙이 바뀐 전략 {row['workflow_name']}",
                            message=(
                                "경주를 시작한 뒤 규칙을 고쳐서 운용으로 넘길 수 없습니다. "
                                "바뀐 규칙으로 다시 넣어 처음부터 재세요."
                            ),
                            details={
                                "arena_id": arena.arena_id,
                                "entry_id": entry_id,
                                "workflow_id": wf_id,
                            },
                            occurred_at_utc=now,
                        )
                    )
                continue

            assert live_graph is not None
            runnable_graphs[entry_id] = live_graph
            syms, lookback = _extract_symbols_and_lookback(live_graph)
            union_symbols.update(syms)
            if lookback > required_lookback:
                required_lookback = lookback

        # 4. Exchange regular market hours guard
        if not force_market_hours and union_symbols and not any(
            is_regular_market_open(sym.exchange, now) for sym in union_symbols
        ):
            return TickShadowArenaResponse(
                arena_id=arena.arena_id,
                tick_id=tick_id,
                as_of_utc=now,
                skipped_market_closed=True,
                entries_processed=0,
                fills_recorded=0,
                invalidated_entry_ids=tuple(invalidated_ids),
            )

        # 5. Fetch ONE frozen EvidenceSnapshot for the union of all symbols (1 fetch/symbol)
        bars_by_symbol: dict[Symbol, tuple[OHLCVBar, ...]] = {}
        quotes_map: dict[str, Decimal] = {}
        bar_dates_map: dict[str, str] = {}
        ordered_symbols = tuple(sorted(union_symbols, key=lambda s: s.canonical))

        for sym in ordered_symbols:
            bars = await self._market_data.get_bars(sym, as_of_utc=now, limit=required_lookback)
            bars_by_symbol[sym] = bars
            if bars:
                latest = bars[-1]
                quotes_map[sym.canonical] = latest.close
                bar_dates_map[sym.canonical] = _symbol_trading_date(sym, latest.timestamp_utc)

        evidence_hash = _compute_evidence_hash(tick_id, now, bars_by_symbol)
        shadow_evidence = ShadowEvidenceSnapshot(
            tick_id=tick_id,
            arena_id=arena.arena_id,
            evidence_hash=evidence_hash,
            as_of_utc=now,
            symbols=ordered_symbols,
            quotes=quotes_map,
            bar_dates=bar_dates_map,
            created_at_utc=now,
        )
        await conn.execute(
            """
            INSERT INTO shadow_evidence_snapshots (
                tick_id, arena_id, evidence_hash, as_of_utc, payload_json, created_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                tick_id,
                arena.arena_id,
                evidence_hash,
                now.isoformat(),
                shadow_evidence.model_dump_json(),
                now.isoformat(),
            ),
        )
        await conn.commit()

        # Persist canonical EvidenceSnapshot for DecisionReceipt linkage
        primary_sym = ordered_symbols[0] if ordered_symbols else None
        primary_bars = bars_by_symbol.get(primary_sym, ()) if primary_sym is not None else ()
        canonical_evidence = EvidenceSnapshot(
            evidence_hash=evidence_hash,
            source_kind="shadow_tick",
            symbol=primary_sym,
            latest_close=primary_bars[-1].close if primary_bars else None,
            bar_timestamp_utc=primary_bars[-1].timestamp_utc if primary_bars else now,
            latest_bar_date=(
                bar_dates_map.get(primary_sym.canonical, "") if primary_sym is not None else ""
            ),
            market_context={
                "arena_id": arena.arena_id,
                "tick_id": tick_id,
                "quotes": json.dumps({k: str(v) for k, v in sorted(quotes_map.items())}),
            },
        )
        await self._store.save_evidence_snapshot(canonical_evidence)

        frozen_market = _FrozenTickMarketData(bars_by_symbol)
        latest_bars = {sym: bars[-1] for sym, bars in bars_by_symbol.items() if bars}
        trading_date = _exchange_trading_date(arena.currency, now)

        # 6. Execute benchmark and every intact runnable strategy inside isolated BacktestBroker
        entries_processed = 0
        fills_recorded = 0
        benchmark_return_pct: Decimal | None = None
        processed_strategy_ids: list[str] = []

        for row in entry_rows:
            entry_id = str(row["entry_id"])
            is_benchmark = int(row["is_benchmark"]) == 1
            status = str(row["status"])
            if not is_benchmark and entry_id not in runnable_graphs:
                continue
            if is_benchmark and status == "withdrawn":
                continue

            entry_fills_count, entry_net_ret = await self._execute_single_entry_tick(
                arena=arena,
                entry_row=row,
                graph=runnable_graphs.get(entry_id),
                tick_id=tick_id,
                evidence_hash=evidence_hash,
                now_utc=now,
                trading_date=trading_date,
                frozen_market=frozen_market,
                latest_bars=latest_bars,
                ordered_symbols=ordered_symbols,
            )
            entries_processed += 1
            fills_recorded += entry_fills_count
            if is_benchmark:
                benchmark_return_pct = entry_net_ret
            else:
                processed_strategy_ids.append(entry_id)

        # 7. Evaluate graduation gates & emit 1-time graduation alert on first eligibility
        newly_graduated: list[str] = []
        for entry_id in processed_strategy_ids:
            view = await self.get_entry_view(
                entry_id,
                benchmark_return_override=benchmark_return_pct,
            )
            fresh_row = await self._fetch_entry_row(entry_id)
            if (
                view.graduation.eligible
                and view.status == "active"
                and int(fresh_row["graduation_notified"]) == 0
            ):
                await conn.execute(
                    """
                    UPDATE shadow_entries
                    SET status = 'graduated',
                        graduated_at_utc = ?,
                        graduation_notified = 1,
                        updated_at_utc = ?
                    WHERE entry_id = ?
                    """,
                    (now.isoformat(), now.isoformat(), entry_id),
                )
                await conn.commit()
                newly_graduated.append(entry_id)
                await self._notifier.send(
                    AlertEvent(
                        kind="shadow_graduation_ready",
                        severity=AlertSeverity.INFO,
                        title=f"모의 경주: 운용으로 넘길 수 있는 전략 {view.workflow_name}",
                        message=(
                            f"조건 {view.graduation.required_total_count}개를 모두 채웠습니다. "
                            "저절로 넘어가지는 않습니다. 앱의 모의 경주 화면에서 넘기세요."
                        ),
                        details={
                            "arena_id": arena.arena_id,
                            "entry_id": entry_id,
                            "workflow_id": view.workflow_id,
                            "net_return_pct": str(view.net_return_pct),
                            "max_drawdown_pct": str(view.max_drawdown_pct),
                            "trading_days": str(view.trading_days_observed),
                        },
                        occurred_at_utc=now,
                    )
                )

        # 8. Record latest tick metadata on arena
        await conn.execute(
            """
            UPDATE shadow_arenas
            SET last_tick_at_utc = ?, last_tick_id = ?, updated_at_utc = ?
            WHERE arena_id = ?
            """,
            (now.isoformat(), tick_id, now.isoformat(), arena.arena_id),
        )
        await conn.commit()

        return TickShadowArenaResponse(
            arena_id=arena.arena_id,
            tick_id=tick_id,
            as_of_utc=now,
            skipped_idempotent=False,
            skipped_market_closed=False,
            evidence_hash=evidence_hash,
            entries_processed=entries_processed,
            fills_recorded=fills_recorded,
            newly_graduated_entry_ids=tuple(newly_graduated),
            invalidated_entry_ids=tuple(invalidated_ids),
        )

    async def _load_last_exits(self, entry_id: str) -> dict[Symbol, datetime]:
        """The daily bar of each symbol's newest virtual sale, for the re-entry cooldown."""
        rows = await self._store.fetch_all(
            """
            SELECT symbol, MAX(filled_at_utc) AS sold_at FROM shadow_fills
            WHERE entry_id = ? AND side = 'sell' GROUP BY symbol
            """,
            (entry_id,),
        )
        exits: dict[Symbol, datetime] = {}
        for row in rows:
            symbol = Symbol.parse(row["symbol"])
            sold_on = exchange_trading_date(
                symbol.exchange, datetime.fromisoformat(row["sold_at"])
            )
            exits[symbol] = session_close_utc(symbol.exchange, sold_on)
        return exits

    async def _execute_single_entry_tick(
        self,
        *,
        arena: ShadowArena,
        entry_row: aiosqlite.Row,
        graph: WorkflowGraph | None,
        tick_id: str,
        evidence_hash: str,
        now_utc: datetime,
        trading_date: str,
        frozen_market: _FrozenTickMarketData,
        latest_bars: dict[Symbol, OHLCVBar],
        ordered_symbols: tuple[Symbol, ...],
    ) -> tuple[int, Decimal]:
        conn = await self._ensure_ready()
        entry_id = str(entry_row["entry_id"])
        workflow_id = str(entry_row["workflow_id"])
        is_benchmark = int(entry_row["is_benchmark"]) == 1
        persisted_positions = await self._load_positions(entry_id)

        raw_last_day = entry_row["last_trading_day"]
        last_day = date.fromisoformat(str(raw_last_day)) if raw_last_day is not None else None

        # Hydrate isolated BacktestBroker with zero link to real broker or real orders table
        bt_broker = BacktestBroker.from_persisted_state(
            cash_krw=Decimal(str(entry_row["cash_krw"])),
            cash_usd=Decimal(str(entry_row["cash_usd"])),
            peak_equity_krw=Decimal(str(entry_row["peak_equity_krw"])),
            peak_equity_usd=Decimal(str(entry_row["peak_equity_usd"])),
            daily_pnl_krw=Decimal(str(entry_row["daily_pnl_krw"])),
            daily_pnl_usd=Decimal(str(entry_row["daily_pnl_usd"])),
            positions=persisted_positions,
            kr_fees=FeeModel.kr_default(),
            us_fees=FeeModel.us_default(),
            fill_timing="same_close",
            order_seq=int(entry_row["order_seq"]),
            current_day=last_day,
            last_exits=await self._load_last_exits(entry_id),
        )
        bt_broker.advance_bar(latest_bars, now_utc)

        shadow_risk = RiskManager(
            RiskConfig(
                max_order_notional_krw=max(arena.initial_cash_krw, Decimal("100000000")),
                max_order_notional_usd=max(arena.initial_cash_usd, Decimal("100000")),
                max_symbol_weight=ONE,
                max_daily_loss_pct=Decimal("0.99"),
                max_drawdown_pct=Decimal("0.99"),
                enforce_market_hours=False,
            )
        )

        ephemeral_store = StateStore(Path(":memory:"))
        await ephemeral_store.open()
        halt_increment = 0
        receipts_to_save: list[DecisionReceipt] = []

        try:
            ephemeral_exec = ExecutionEngine(
                broker=bt_broker,
                risk_manager=shadow_risk,
                store=ephemeral_store,
                notifier=CompositeNotifier(),
            )
            step_run_id = f"sh-{entry_id[:12]}-{hashlib.sha256(tick_id.encode('utf-8')).hexdigest()[:12]}"

            if is_benchmark:
                bench_sym = arena.benchmark_symbol or (ordered_symbols[0] if ordered_symbols else None)
                if bench_sym is not None and bench_sym in latest_bars:
                    snap_before = await bt_broker.get_account_snapshot()
                    held = snap_before.position_for(bench_sym)
                    if held is None or held.quantity <= ZERO:
                        bar = latest_bars[bench_sym]
                        cur = bench_sym.exchange.currency
                        avail = snap_before.balances[cur].cash_available
                        fees = FeeModel.kr_default() if cur == Currency.KRW else FeeModel.us_default()
                        qty = _compute_benchmark_buy_qty(
                            available_cash=avail,
                            close_price=bar.close,
                            fees=fees,
                        )
                        if qty >= ONE:
                            intent = OrderIntent(
                                strategy_id=BENCHMARK_WORKFLOW_ID,
                                run_id=step_run_id,
                                symbol=bench_sym,
                                side=OrderSide.BUY,
                                quantity=qty,
                                spec=MarketOrderSpec(),
                                reference_price=bar.close,
                                rationale="Shadow Arena Buy & Hold benchmark initial allocation",
                                created_at_utc=now_utc,
                            )
                            with contextlib.suppress(
                                RiskRejectedError, KillSwitchActiveError, BrokerRejectedError
                            ):
                                await ephemeral_exec.process_intent(intent, now_utc=now_utc)
            elif graph is not None:
                wf_result = await self._runner.run(
                    graph,
                    run_id=step_run_id,
                    mode=TradingMode.BACKTEST,
                    as_of_utc=now_utc,
                    market=frozen_market,
                    portfolio=bt_broker,
                    llm=self._llm,
                )
                primary_sym = ordered_symbols[0] if ordered_symbols else None

                if wf_result.halted_reason is not None:
                    halt_increment = 1
                    receipts_to_save.append(
                        DecisionReceipt(
                            receipt_id=f"shrcpt-{uuid.uuid4().hex[:20]}",
                            run_id=step_run_id,
                            schedule_id=entry_id,
                            workflow_id=workflow_id,
                            mode=TradingMode.BACKTEST,
                            channel=ExecutionChannel.SHADOW_ARENA,
                            symbol=primary_sym,
                            outcome=DecisionOutcome.HALTED_ERROR,
                            primary_reason_code=ReasonCode.NODE_ERROR,
                            reason_params={"halted_reason": wf_result.halted_reason},
                            evidence_hash=evidence_hash,
                            decided_at_utc=now_utc,
                            last_observed_at_utc=now_utc,
                            tags=(f"arena:{arena.arena_id}", f"entry:{entry_id}", f"tick:{tick_id}"),
                        )
                    )
                elif not wf_result.intents:
                    receipts_to_save.append(
                        DecisionReceipt(
                            receipt_id=f"shrcpt-{uuid.uuid4().hex[:20]}",
                            run_id=step_run_id,
                            schedule_id=entry_id,
                            workflow_id=workflow_id,
                            mode=TradingMode.BACKTEST,
                            channel=ExecutionChannel.SHADOW_ARENA,
                            symbol=primary_sym,
                            outcome=DecisionOutcome.HOLD_NO_SIGNAL,
                            primary_reason_code=ReasonCode.CONDITION_NOT_MET,
                            evidence_hash=evidence_hash,
                            decided_at_utc=now_utc,
                            last_observed_at_utc=now_utc,
                            tags=(f"arena:{arena.arena_id}", f"entry:{entry_id}", f"tick:{tick_id}"),
                        )
                    )
                else:
                    for intent in wf_result.intents:
                        try:
                            rec = await ephemeral_exec.process_intent(intent, now_utc=now_utc)
                            receipts_to_save.append(
                                DecisionReceipt(
                                    receipt_id=f"shrcpt-{uuid.uuid4().hex[:20]}",
                                    run_id=step_run_id,
                                    schedule_id=entry_id,
                                    workflow_id=workflow_id,
                                    order_idempotency_key=rec.idempotency_key,
                                    mode=TradingMode.BACKTEST,
                                    channel=ExecutionChannel.SHADOW_ARENA,
                                    symbol=intent.symbol,
                                    side=intent.side,
                                    quantity=intent.quantity,
                                    reference_price=intent.reference_price,
                                    outcome=DecisionOutcome.ORDER_FILLED,
                                    primary_reason_code=ReasonCode.CONDITION_MET,
                                    reason_params={"broker_order_id": rec.broker_order_id or ""},
                                    evidence_hash=evidence_hash,
                                    decided_at_utc=now_utc,
                                    last_observed_at_utc=now_utc,
                                    tags=(
                                        f"arena:{arena.arena_id}",
                                        f"entry:{entry_id}",
                                        f"tick:{tick_id}",
                                    ),
                                )
                            )
                        except RiskRejectedError as exc:
                            receipts_to_save.append(
                                DecisionReceipt(
                                    receipt_id=f"shrcpt-{uuid.uuid4().hex[:20]}",
                                    run_id=step_run_id,
                                    schedule_id=entry_id,
                                    workflow_id=workflow_id,
                                    mode=TradingMode.BACKTEST,
                                    channel=ExecutionChannel.SHADOW_ARENA,
                                    symbol=intent.symbol,
                                    side=intent.side,
                                    quantity=intent.quantity,
                                    reference_price=intent.reference_price,
                                    outcome=DecisionOutcome.RISK_REJECTED,
                                    primary_reason_code=ReasonCode.RISK_ORDER_NOTIONAL,
                                    reason_params={"reason": "; ".join(exc.reasons)[:200]},
                                    evidence_hash=evidence_hash,
                                    decided_at_utc=now_utc,
                                    last_observed_at_utc=now_utc,
                                    tags=(
                                        f"arena:{arena.arena_id}",
                                        f"entry:{entry_id}",
                                        f"tick:{tick_id}",
                                    ),
                                )
                            )
                        except BrokerRejectedError as exc:
                            receipts_to_save.append(
                                DecisionReceipt(
                                    receipt_id=f"shrcpt-{uuid.uuid4().hex[:20]}",
                                    run_id=step_run_id,
                                    schedule_id=entry_id,
                                    workflow_id=workflow_id,
                                    mode=TradingMode.BACKTEST,
                                    channel=ExecutionChannel.SHADOW_ARENA,
                                    symbol=intent.symbol,
                                    side=intent.side,
                                    quantity=intent.quantity,
                                    reference_price=intent.reference_price,
                                    outcome=DecisionOutcome.BROKER_REJECTED,
                                    primary_reason_code=ReasonCode.BROKER_REJECTED,
                                    reason_params={"reason": str(exc)[:200]},
                                    evidence_hash=evidence_hash,
                                    decided_at_utc=now_utc,
                                    last_observed_at_utc=now_utc,
                                    tags=(
                                        f"arena:{arena.arena_id}",
                                        f"entry:{entry_id}",
                                        f"tick:{tick_id}",
                                    ),
                                )
                            )
        finally:
            await ephemeral_store.close()

        snap = await bt_broker.get_account_snapshot()
        bal_krw = snap.balances[Currency.KRW]
        bal_usd = snap.balances[Currency.USD]
        new_fills = bt_broker.fills

        net_return_pct = _compute_net_return_pct(
            currency=arena.currency,
            initial_cash_krw=arena.initial_cash_krw,
            initial_cash_usd=arena.initial_cash_usd,
            equity_krw=bal_krw.total_equity,
            equity_usd=bal_usd.total_equity,
        )
        cur_drawdown_pct = _compute_drawdown_pct(
            currency=arena.currency,
            peak_equity_krw=bal_krw.peak_equity,
            peak_equity_usd=bal_usd.peak_equity,
            equity_krw=bal_krw.total_equity,
            equity_usd=bal_usd.total_equity,
        )
        prev_max_dd = Decimal(str(entry_row["max_drawdown_pct"]))
        updated_max_dd = max(prev_max_dd, cur_drawdown_pct)
        updated_halt_count = int(entry_row["halt_count"]) + halt_increment
        now_iso = now_utc.isoformat()

        # Atomically commit entry ledger + positions + fills + equity point
        try:
            await conn.execute(
                """
                UPDATE shadow_entries
                SET cash_krw = ?,
                    cash_usd = ?,
                    peak_equity_krw = ?,
                    peak_equity_usd = ?,
                    daily_pnl_krw = ?,
                    daily_pnl_usd = ?,
                    last_trading_day = ?,
                    max_drawdown_pct = ?,
                    order_seq = ?,
                    halt_count = ?,
                    updated_at_utc = ?
                WHERE entry_id = ?
                """,
                (
                    str(_q4(bal_krw.cash_available)),
                    str(_q4(bal_usd.cash_available)),
                    str(_q4(bal_krw.peak_equity)),
                    str(_q4(bal_usd.peak_equity)),
                    str(_q4(bal_krw.daily_pnl)),
                    str(_q4(bal_usd.daily_pnl)),
                    now_utc.date().isoformat(),
                    str(updated_max_dd),
                    bt_broker.order_seq,
                    updated_halt_count,
                    now_iso,
                    entry_id,
                ),
            )

            await conn.execute("DELETE FROM shadow_positions WHERE entry_id = ?", (entry_id,))
            for pos in snap.positions:
                if pos.quantity <= ZERO:
                    continue
                hwm = pos.high_watermark if pos.high_watermark is not None else max(pos.avg_cost, pos.last_price)
                await conn.execute(
                    """
                    INSERT INTO shadow_positions (
                        entry_id, symbol, quantity, avg_cost, last_price,
                        currency, high_watermark, updated_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry_id,
                        pos.symbol.canonical,
                        str(pos.quantity),
                        str(_q4(pos.avg_cost)),
                        str(_q4(pos.last_price)),
                        pos.currency.value,
                        str(_q4(hwm)),
                        now_iso,
                    ),
                )

            for fill in new_fills:
                fill_id = f"shfill-{uuid.uuid4().hex[:16]}"
                await conn.execute(
                    """
                    INSERT INTO shadow_fills (
                        fill_id, entry_id, arena_id, tick_id, broker_order_id,
                        idempotency_key, symbol, side, quantity, fill_price,
                        commission, tax, slippage_cost, realized_pnl, filled_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        fill_id,
                        entry_id,
                        arena.arena_id,
                        tick_id,
                        fill.broker_order_id,
                        fill.idempotency_key,
                        fill.symbol.canonical,
                        fill.side.value,
                        str(fill.quantity),
                        str(_q4(fill.fill_price)),
                        str(_q4(fill.commission)),
                        str(_q4(fill.tax)),
                        str(_q4(fill.slippage_cost)),
                        str(_q4(fill.realized_pnl)) if fill.realized_pnl is not None else None,
                        fill.filled_at_utc.isoformat(),
                    ),
                )

            await conn.execute(
                """
                INSERT OR REPLACE INTO shadow_equity_snapshots (
                    entry_id, tick_id, arena_id, trading_date, timestamp_utc,
                    equity_krw, equity_usd, cash_krw, cash_usd,
                    drawdown_pct, net_return_pct
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry_id,
                    tick_id,
                    arena.arena_id,
                    trading_date,
                    now_iso,
                    str(_q4(bal_krw.total_equity)),
                    str(_q4(bal_usd.total_equity)),
                    str(_q4(bal_krw.cash_available)),
                    str(_q4(bal_usd.cash_available)),
                    str(cur_drawdown_pct),
                    str(net_return_pct),
                ),
            )
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise

        # Save canonical DecisionReceipts in main store (isolated under SHADOW_ARENA channel)
        for receipt in receipts_to_save:
            await self._store.save_receipt_with_coalescing(receipt)

        return len(new_fills), net_return_pct

    # ------------------------------------------------------------------
    # Leaderboard, entry views, and receipts
    # ------------------------------------------------------------------

    async def get_leaderboard(self, arena_id: str) -> ShadowLeaderboardResponse:
        conn = await self._ensure_ready()
        arena = await self.get_arena(arena_id)

        async with conn.execute(
            """
            SELECT * FROM shadow_entries
            WHERE arena_id = ? AND status != 'withdrawn'
            ORDER BY is_benchmark DESC, enrolled_at_utc ASC
            """,
            (arena_id,),
        ) as cur:
            rows = list(await cur.fetchall())

        benchmark_view: ShadowEntryView | None = None
        benchmark_return: Decimal | None = None

        for row in rows:
            if int(row["is_benchmark"]) == 1:
                benchmark_view = await self._build_entry_view(arena, row, benchmark_return=None)
                benchmark_return = benchmark_view.net_return_pct
                break

        strategy_views: list[ShadowEntryView] = []
        for row in rows:
            if int(row["is_benchmark"]) == 1:
                continue
            view = await self._build_entry_view(arena, row, benchmark_return=benchmark_return)
            strategy_views.append(view)

        # Rank strategies by net_return_pct DESC, then max_drawdown_pct ASC, then entry_id ASC
        strategy_views.sort(
            key=lambda e: (-e.net_return_pct, e.max_drawdown_pct, e.entry_id),
        )
        ranked_entries = tuple(
            view.model_copy(update={"rank": idx})
            for idx, view in enumerate(strategy_views, start=1)
        )

        latest_evidence = await self._load_latest_evidence(arena_id)
        recent_fills = await self._load_arena_fills(arena_id, limit=50)

        return ShadowLeaderboardResponse(
            arena=arena,
            entries=ranked_entries,
            benchmark=benchmark_view,
            latest_evidence=latest_evidence,
            recent_fills=recent_fills,
        )

    async def get_entry_view(
        self,
        entry_id: str,
        *,
        benchmark_return_override: Decimal | None = None,
    ) -> ShadowEntryView:
        conn = await self._ensure_ready()
        row = await self._fetch_entry_row(entry_id)
        arena = await self.get_arena(str(row["arena_id"]))

        bench_return = benchmark_return_override
        if bench_return is None and int(row["is_benchmark"]) == 0:
            async with conn.execute(
                """
                SELECT * FROM shadow_entries
                WHERE arena_id = ? AND is_benchmark = 1
                LIMIT 1
                """,
                (arena.arena_id,),
            ) as cur:
                bench_row = await cur.fetchone()
            if bench_row is not None:
                bench_view = await self._build_entry_view(arena, bench_row, benchmark_return=None)
                bench_return = bench_view.net_return_pct

        return await self._build_entry_view(arena, row, benchmark_return=bench_return)

    async def list_entry_receipts(
        self,
        entry_id: str,
        *,
        limit: int = 50,
    ) -> list[DecisionReceipt]:
        await self._ensure_ready()
        _ = await self._fetch_entry_row(entry_id)
        return await self._store.list_receipts(schedule_id=entry_id, limit=limit)

    # ------------------------------------------------------------------
    # Real-Account Promotion Gate (Human-Confirmed, Paper-First Safe)
    # ------------------------------------------------------------------

    async def promote_entry(
        self,
        entry_id: str,
        req: PromoteShadowEntryRequest,
        *,
        now_utc: datetime | None = None,
        trading_mode: TradingMode | None = None,
    ) -> PromoteShadowEntryResponse:
        """Promote a graduated Shadow entry into a StrategySchedule with strict safety gates."""
        conn = await self._ensure_ready()
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        effective_mode = trading_mode or self._trading_mode

        if not req.confirm:
            raise ShadowValidationError(
                "Explicit human confirmation (confirm=True) is required before promotion.",
                code="confirmation_required",
            )

        row = await self._fetch_entry_row(entry_id)
        if int(row["is_benchmark"]) == 1:
            raise ShadowConflictError(
                "Buy & Hold benchmark baseline cannot be promoted.",
                code="benchmark_not_promotable",
            )
        if str(row["status"]) == "withdrawn":
            raise ShadowConflictError(
                f"Withdrawn entry {entry_id!r} cannot be promoted.",
                code="entry_withdrawn",
            )

        arena = await self.get_arena(str(row["arena_id"]))
        workflow_id = str(row["workflow_id"])
        enrolled_hash = str(row["enrolled_graph_hash"])

        # Re-verify live graph hash integrity right at promotion time
        raw_wf = await self._store.get_workflow_json(workflow_id)
        if raw_wf is None:
            await conn.execute(
                """
                UPDATE shadow_entries
                SET status = 'invalidated_edited', updated_at_utc = ?
                WHERE entry_id = ?
                """,
                (now.isoformat(), entry_id),
            )
            await conn.commit()
            raise ShadowConflictError(
                f"Workflow {workflow_id!r} was deleted after enrollment; promotion blocked.",
                code="version_hash_mismatch",
            )

        live_graph = WorkflowGraph.model_validate_json(raw_wf)
        live_hash = compute_workflow_version_hash(live_graph)
        if live_hash != enrolled_hash:
            await conn.execute(
                """
                UPDATE shadow_entries
                SET status = 'invalidated_edited', updated_at_utc = ?
                WHERE entry_id = ?
                """,
                (now.isoformat(), entry_id),
            )
            await conn.commit()
            raise ShadowConflictError(
                "Workflow graph was edited after Shadow enrollment; version hash mismatch blocks promotion.",
                code="version_hash_mismatch",
            )

        # Re-evaluate all deterministic graduation gates fresh from persisted state
        entry_view = await self.get_entry_view(entry_id)
        if not entry_view.graduation.eligible:
            reasons = ", ".join(entry_view.graduation.blocking_reasons)
            raise ShadowConflictError(
                f"Entry {entry_id!r} has not satisfied all graduation gates: {reasons}",
                code="graduation_gates_failed",
            )

        # Kill Switch check: block promotion to AUTO while Kill Switch is active (HTTP 423)
        if req.target_policy == ExecutionPolicy.AUTO:
            ks = await self._store.get_kill_switch()
            if ks.active:
                raise KillSwitchActiveError(
                    f"Cannot promote to AUTO policy while Kill Switch is active ({ks.reason or 'no reason'})."
                )

        schedule_id = f"shadow-{entry_id[:16]}"
        schedule_name = req.schedule_name or f"{entry_view.workflow_name} (모의 경주에서)"
        saved_sched = await self._store.upsert_schedule(
            schedule_id=schedule_id,
            workflow_id=workflow_id,
            name=schedule_name,
            enabled=req.enable_schedule,
            interval_seconds=req.interval_seconds,
            market_hours_only=req.market_hours_only,
            execution_policy=req.target_policy.value,
        )
        schedule = StrategySchedule.model_validate(saved_sched)

        await conn.execute(
            """
            UPDATE shadow_entries
            SET status = 'promoted',
                promoted_schedule_id = ?,
                promoted_at_utc = ?,
                updated_at_utc = ?
            WHERE entry_id = ?
            """,
            (schedule.schedule_id, now.isoformat(), now.isoformat(), entry_id),
        )
        await conn.commit()

        await self._notifier.send(
            AlertEvent(
                kind="shadow_promoted",
                severity=AlertSeverity.INFO,
                title=f"모의 경주에서 운용으로 넘김: {entry_view.workflow_name}",
                message=(
                    f"{MODE_WORD[effective_mode]} 계좌에서 운용합니다. 매매 모드는 바뀌지 않았습니다."
                ),
                details={
                    "arena_id": arena.arena_id,
                    "entry_id": entry_id,
                    "schedule_id": schedule.schedule_id,
                    "execution_policy": req.target_policy.value,
                    "trading_mode": effective_mode.value,
                },
                occurred_at_utc=now,
            )
        )

        updated_view = await self.get_entry_view(entry_id)
        return PromoteShadowEntryResponse(
            entry=updated_view,
            schedule=schedule,
            trading_mode=effective_mode,
            message=(
                f"'{entry_view.workflow_name}' 전략을 {MODE_WORD[effective_mode]} 계좌의 운용으로 넘겼습니다."
            ),
        )

    # ------------------------------------------------------------------
    # Internal persistence readers
    # ------------------------------------------------------------------

    async def _fetch_entry_row(self, entry_id: str) -> aiosqlite.Row:
        conn = await self._ensure_ready()
        async with conn.execute(
            "SELECT * FROM shadow_entries WHERE entry_id = ?",
            (entry_id,),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            raise ShadowNotFoundError(f"Shadow entry not found: {entry_id!r}")
        return row

    async def _load_positions(self, entry_id: str) -> tuple[Position, ...]:
        conn = await self._ensure_ready()
        async with conn.execute(
            "SELECT * FROM shadow_positions WHERE entry_id = ? ORDER BY symbol ASC",
            (entry_id,),
        ) as cur:
            rows = await cur.fetchall()
        return tuple(
            Position(
                symbol=Symbol.parse(str(r["symbol"])),
                quantity=Decimal(str(r["quantity"])),
                avg_cost=Decimal(str(r["avg_cost"])),
                last_price=Decimal(str(r["last_price"])),
                currency=Currency(str(r["currency"])),
                high_watermark=Decimal(str(r["high_watermark"])),
            )
            for r in rows
        )

    async def _load_equity_curve(self, entry_id: str) -> tuple[ShadowEquityPoint, ...]:
        conn = await self._ensure_ready()
        async with conn.execute(
            """
            SELECT * FROM shadow_equity_snapshots
            WHERE entry_id = ?
            ORDER BY timestamp_utc ASC
            """,
            (entry_id,),
        ) as cur:
            rows = await cur.fetchall()
        return tuple(
            ShadowEquityPoint(
                tick_id=str(r["tick_id"]),
                entry_id=str(r["entry_id"]),
                trading_date=str(r["trading_date"]),
                timestamp_utc=datetime.fromisoformat(str(r["timestamp_utc"])),
                equity_krw=Decimal(str(r["equity_krw"])),
                equity_usd=Decimal(str(r["equity_usd"])),
                cash_krw=Decimal(str(r["cash_krw"])),
                cash_usd=Decimal(str(r["cash_usd"])),
                drawdown_pct=Decimal(str(r["drawdown_pct"])),
                net_return_pct=Decimal(str(r["net_return_pct"])),
            )
            for r in rows
        )

    async def _load_fill_stats(self, entry_id: str) -> tuple[int, int, int]:
        conn = await self._ensure_ready()
        async with conn.execute(
            "SELECT realized_pnl FROM shadow_fills WHERE entry_id = ?",
            (entry_id,),
        ) as cur:
            rows = list(await cur.fetchall())
        total_fills = len(rows)
        closed_trades = 0
        winning_trades = 0
        for r in rows:
            if r["realized_pnl"] is not None:
                closed_trades += 1
                if Decimal(str(r["realized_pnl"])) > ZERO:
                    winning_trades += 1
        return total_fills, closed_trades, winning_trades

    async def _load_latest_evidence(self, arena_id: str) -> ShadowEvidenceSnapshot | None:
        conn = await self._ensure_ready()
        async with conn.execute(
            """
            SELECT payload_json FROM shadow_evidence_snapshots
            WHERE arena_id = ?
            ORDER BY as_of_utc DESC
            LIMIT 1
            """,
            (arena_id,),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        return ShadowEvidenceSnapshot.model_validate_json(str(row["payload_json"]))

    async def _load_arena_fills(
        self, arena_id: str, *, limit: int = 50
    ) -> tuple[ShadowFillRecord, ...]:
        conn = await self._ensure_ready()
        async with conn.execute(
            """
            SELECT * FROM shadow_fills
            WHERE arena_id = ?
            ORDER BY filled_at_utc DESC
            LIMIT ?
            """,
            (arena_id, limit),
        ) as cur:
            rows = await cur.fetchall()
        return tuple(
            ShadowFillRecord(
                fill_id=str(r["fill_id"]),
                entry_id=str(r["entry_id"]),
                arena_id=str(r["arena_id"]),
                tick_id=str(r["tick_id"]),
                broker_order_id=str(r["broker_order_id"]),
                idempotency_key=str(r["idempotency_key"]),
                symbol=Symbol.parse(str(r["symbol"])),
                side=OrderSide(str(r["side"])),
                quantity=Decimal(str(r["quantity"])),
                fill_price=Decimal(str(r["fill_price"])),
                commission=Decimal(str(r["commission"])),
                tax=Decimal(str(r["tax"])),
                slippage_cost=Decimal(str(r["slippage_cost"])),
                realized_pnl=(
                    Decimal(str(r["realized_pnl"])) if r["realized_pnl"] is not None else None
                ),
                filled_at_utc=datetime.fromisoformat(str(r["filled_at_utc"])),
            )
            for r in rows
        )

    async def _build_entry_view(
        self,
        arena: ShadowArena,
        row: aiosqlite.Row,
        *,
        benchmark_return: Decimal | None,
    ) -> ShadowEntryView:
        entry_id = str(row["entry_id"])
        workflow_id = str(row["workflow_id"])
        is_benchmark = int(row["is_benchmark"]) == 1
        enrolled_hash = str(row["enrolled_graph_hash"])
        status = cast(ShadowEntryStatus, str(row["status"]))

        positions = await self._load_positions(entry_id)
        equity_curve = await self._load_equity_curve(entry_id)
        total_fills, closed_trades, winning_trades = await self._load_fill_stats(entry_id)
        trading_days = len({pt.trading_date for pt in equity_curve})

        cash_krw = Decimal(str(row["cash_krw"]))
        cash_usd = Decimal(str(row["cash_usd"]))
        peak_krw = Decimal(str(row["peak_equity_krw"]))
        peak_usd = Decimal(str(row["peak_equity_usd"]))

        if equity_curve:
            equity_krw = equity_curve[-1].equity_krw
            equity_usd = equity_curve[-1].equity_usd
        else:
            equity_krw = cash_krw + sum(
                (p.market_value for p in positions if p.currency == Currency.KRW),
                ZERO,
            )
            equity_usd = cash_usd + sum(
                (p.market_value for p in positions if p.currency == Currency.USD),
                ZERO,
            )

        net_return_pct = _compute_net_return_pct(
            currency=arena.currency,
            initial_cash_krw=arena.initial_cash_krw,
            initial_cash_usd=arena.initial_cash_usd,
            equity_krw=equity_krw,
            equity_usd=equity_usd,
        )
        max_drawdown_pct = Decimal(str(row["max_drawdown_pct"]))
        win_rate_pct = (
            _q4(Decimal(winning_trades) / Decimal(closed_trades))
            if closed_trades > 0
            else ZERO
        )
        halt_count = int(row["halt_count"])

        # Live workflow hash verification (never mutates DB on read; reflects live drift immediately)
        live_hash: str | None = enrolled_hash
        version_intact = True
        if not is_benchmark:
            raw_wf = await self._store.get_workflow_json(workflow_id)
            if raw_wf is None:
                live_hash = None
                version_intact = False
            else:
                live_graph = WorkflowGraph.model_validate_json(raw_wf)
                live_hash = compute_workflow_version_hash(live_graph)
                version_intact = live_hash == enrolled_hash
            if not version_intact and status in {"active", "graduated"}:
                status = "invalidated_edited"

        graduation = evaluate_graduation_gates(
            policy=arena.policy,
            trading_days_observed=trading_days,
            max_drawdown_pct=max_drawdown_pct,
            closed_trades=closed_trades,
            net_return_pct=net_return_pct,
            version_intact=version_intact,
            halt_count=halt_count,
            benchmark_return_pct=None if is_benchmark else benchmark_return,
        )

        return ShadowEntryView(
            entry_id=entry_id,
            arena_id=arena.arena_id,
            workflow_id=workflow_id,
            workflow_name=str(row["workflow_name"]),
            is_benchmark=is_benchmark,
            rank=None,
            status=status,
            enrolled_graph_hash=enrolled_hash,
            live_graph_hash=live_hash,
            version_intact=version_intact,
            cash_krw=_q4(cash_krw),
            cash_usd=_q4(cash_usd),
            equity_krw=_q4(equity_krw),
            equity_usd=_q4(equity_usd),
            peak_equity_krw=_q4(peak_krw),
            peak_equity_usd=_q4(peak_usd),
            net_return_pct=net_return_pct,
            benchmark_alpha_pct=graduation.benchmark_alpha_pct,
            max_drawdown_pct=_q4(max_drawdown_pct),
            trading_days_observed=trading_days,
            total_fills=total_fills,
            closed_trades=closed_trades,
            winning_trades=winning_trades,
            win_rate_pct=win_rate_pct,
            halt_count=halt_count,
            positions=positions,
            equity_curve=equity_curve,
            graduation=graduation,
            promoted_schedule_id=(
                str(row["promoted_schedule_id"])
                if row["promoted_schedule_id"] is not None
                else None
            ),
            enrolled_at_utc=datetime.fromisoformat(str(row["enrolled_at_utc"])),
            graduated_at_utc=(
                datetime.fromisoformat(str(row["graduated_at_utc"]))
                if row["graduated_at_utc"] is not None
                else None
            ),
            promoted_at_utc=(
                datetime.fromisoformat(str(row["promoted_at_utc"]))
                if row["promoted_at_utc"] is not None
                else None
            ),
            updated_at_utc=datetime.fromisoformat(str(row["updated_at_utc"])),
        )


def _row_to_arena(row: aiosqlite.Row) -> ShadowArena:
    raw_bench = row["benchmark_symbol"]
    raw_last_tick = row["last_tick_at_utc"]
    raw_last_id = row["last_tick_id"]
    return ShadowArena(
        arena_id=str(row["arena_id"]),
        name=str(row["name"]),
        description=str(row["description"]),
        currency=Currency(str(row["currency"])),
        initial_cash_krw=Decimal(str(row["initial_cash_krw"])),
        initial_cash_usd=Decimal(str(row["initial_cash_usd"])),
        benchmark_symbol=Symbol.parse(str(raw_bench)) if raw_bench is not None else None,
        tick_interval_seconds=int(row["tick_interval_seconds"]),
        policy=GraduationGatePolicy.model_validate_json(str(row["policy_json"])),
        status=cast(ShadowArenaStatus, str(row["status"])),
        last_tick_at_utc=(
            datetime.fromisoformat(str(raw_last_tick)) if raw_last_tick is not None else None
        ),
        last_tick_id=str(raw_last_id) if raw_last_id is not None else None,
        created_at_utc=datetime.fromisoformat(str(row["created_at_utc"])),
        updated_at_utc=datetime.fromisoformat(str(row["updated_at_utc"])),
    )
