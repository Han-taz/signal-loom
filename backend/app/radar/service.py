"""Market Radar service: SQLite persistence, incremental scanner, and DST-aware briefings (B.1, B.2, B.3, G.6)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Literal, Protocol, cast, runtime_checkable
from zoneinfo import ZoneInfo

from app.db.store import StateStore
from app.domain.errors import BrokerRateLimitError, BrokerUnavailableError
from app.domain.models import Symbol, TradingMode
from app.domain.receipts import EvidenceSnapshot
from app.market.symbols import SYMBOL_CATALOG
from app.notifications.base import AlertEvent, AlertSeverity, CompositeNotifier, Notifier
from app.notifications.outbox import DurableOutboxNotifier
from app.radar.models import (
    BellwetherQuote,
    RadarBriefingDeliveryResult,
    RadarBriefingResponse,
    RadarMarketFilter,
    RadarScanScope,
    RadarScanStatus,
    RadarScanSummary,
    RadarScanTriggerResponse,
    RadarSignal,
    RadarSignalKind,
)
from app.radar.scoring import (
    format_pct_str,
    popular_rank_for,
    score_symbol_bars,
    sort_radar_signals,
)
from app.radar.spillover import (
    KR_SPILLOVER_TARGET_SYMBOLS,
    US_BELLWETHER_SYMBOLS,
    evaluate_us_kr_spillover,
)
from app.workflow.models import OHLCVBar

logger = logging.getLogger(__name__)

KR_TZ = ZoneInfo("Asia/Seoul")
US_TZ = ZoneInfo("America/New_York")

_KR_BRIEFING_START = time(8, 30)
_KR_BRIEFING_END = time(9, 0)
_US_BRIEFING_START = time(8, 30)
_US_BRIEFING_END = time(9, 30)

RADAR_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS radar_scans (
    scan_id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at_utc TEXT NOT NULL,
    completed_at_utc TEXT,
    symbols_targeted INTEGER NOT NULL DEFAULT 0,
    symbols_scored INTEGER NOT NULL DEFAULT 0,
    symbols_skipped INTEGER NOT NULL DEFAULT 0,
    signals_found INTEGER NOT NULL DEFAULT 0,
    cache_hits INTEGER NOT NULL DEFAULT 0,
    broker_fetches INTEGER NOT NULL DEFAULT 0,
    rate_limited INTEGER NOT NULL DEFAULT 0,
    error_message TEXT NOT NULL DEFAULT '',
    bellwethers_json TEXT NOT NULL DEFAULT '[]'
);

CREATE INDEX IF NOT EXISTS idx_radar_scans_started
    ON radar_scans (started_at_utc DESC);

CREATE TABLE IF NOT EXISTS radar_signals (
    scan_id TEXT NOT NULL,
    evidence_hash TEXT NOT NULL,
    symbol TEXT NOT NULL,
    market TEXT NOT NULL,
    signal_kind TEXT NOT NULL,
    score TEXT NOT NULL,
    popular_rank INTEGER NOT NULL DEFAULT 999,
    is_stale INTEGER NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL,
    created_at_utc TEXT NOT NULL,
    PRIMARY KEY (scan_id, symbol, signal_kind)
);

CREATE INDEX IF NOT EXISTS idx_radar_signals_scan
    ON radar_signals (scan_id);

CREATE TABLE IF NOT EXISTS radar_briefing_deliveries (
    session_key TEXT NOT NULL,
    trading_date TEXT NOT NULL,
    scan_id TEXT,
    signals_count INTEGER NOT NULL DEFAULT 0,
    delivered_at_utc TEXT NOT NULL,
    PRIMARY KEY (session_key, trading_date)
);
"""


@runtime_checkable
class DailyBarDataSource(Protocol):
    """Protocol satisfied by LiveBrokerMarketDataProvider for historical daily bars."""

    async def get_daily_bars(
        self,
        symbol: Symbol,
        *,
        as_of_utc: datetime | None = None,
        limit: int = 120,
        refresh: bool = False,
    ) -> tuple[tuple[OHLCVBar, ...], Literal["broker", "cache"]]: ...


async def ensure_radar_schema(store: StateStore) -> None:
    """Idempotently create Market Radar SQLite tables on the shared StateStore connection."""
    conn = store._require_conn()
    await conn.executescript(RADAR_SCHEMA_SQL)
    await conn.commit()


def _rows_to_ohlcv_bars(rows: list[dict[str, str | int]]) -> tuple[OHLCVBar, ...]:
    return tuple(
        OHLCVBar(
            symbol=Symbol.parse(str(row["symbol"])),
            timestamp_utc=datetime.fromisoformat(str(row["timestamp_utc"])),
            open=Decimal(str(row["open"])),
            high=Decimal(str(row["high"])),
            low=Decimal(str(row["low"])),
            close=Decimal(str(row["close"])),
            volume=int(row["volume"]),
        )
        for row in rows
    )


def build_default_tier1_symbols() -> tuple[Symbol, ...]:
    """Curated Tier-1 scan universe: all US bellwethers, KR spillover targets, and top popular symbols."""
    ordered: dict[str, Symbol] = {}
    for sym in US_BELLWETHER_SYMBOLS:
        ordered[sym.canonical] = sym
    for sym in KR_SPILLOVER_TARGET_SYMBOLS:
        ordered[sym.canonical] = sym
    popular_entries = sorted(
        SYMBOL_CATALOG,
        key=lambda e: (e.popular_rank, 0 if e.exchange.is_domestic_kr else 1, e.ticker),
    )
    for entry in popular_entries[:24]:
        sym = Symbol(exchange=entry.exchange, ticker=entry.ticker)
        ordered[sym.canonical] = sym
    return tuple(ordered.values())


def build_catalog_symbols(market: Literal["all", "kr", "us"] = "all") -> tuple[Symbol, ...]:
    """Return curated catalog symbols ordered by tier/popularity for deterministic scanning."""
    entries = sorted(
        SYMBOL_CATALOG,
        key=lambda e: (e.popular_rank, 0 if e.exchange.is_domestic_kr else 1, e.ticker),
    )
    out: list[Symbol] = []
    for entry in entries:
        if market == "kr" and not entry.exchange.is_domestic_kr:
            continue
        if market == "us" and not entry.exchange.is_us:
            continue
        out.append(Symbol(exchange=entry.exchange, ticker=entry.ticker))
    return tuple(out)


class MarketRadarService:
    """Two-tier incremental Market Radar scanner, SQLite briefing reader, and alert scheduler."""

    def __init__(
        self,
        *,
        store: StateStore,
        market_data: DailyBarDataSource,
        notifier: Notifier | None = None,
        mode: TradingMode = TradingMode.PAPER,
        paper_fetch_delay_seconds: Decimal = Decimal("0.55"),
        rate_limit_cooldown_seconds: int = 300,
        bar_limit: int = 60,
        tier1_symbols: Sequence[Symbol] | None = None,
        catalog_symbols: Sequence[Symbol] | None = None,
    ) -> None:
        self._store = store
        self._market_data = market_data
        self._notifier: Notifier = notifier or CompositeNotifier()
        self._mode = mode
        self._paper_fetch_delay = max(Decimal("0"), paper_fetch_delay_seconds)
        self._cooldown_delta = timedelta(seconds=max(1, rate_limit_cooldown_seconds))
        self._bar_limit = max(21, min(bar_limit, 365))
        self._tier1_override = tuple(tier1_symbols) if tier1_symbols is not None else None
        self._catalog_override = tuple(catalog_symbols) if catalog_symbols is not None else None

        self._schema_ready = False
        self._scan_lock = asyncio.Lock()
        self._briefing_lock = asyncio.Lock()
        self._active_scan_task: asyncio.Task[RadarScanSummary] | None = None
        self._rate_limit_cooldown_until_utc: datetime | None = None

    @property
    def store(self) -> StateStore:
        return self._store

    @property
    def notifier(self) -> Notifier:
        return self._notifier

    @property
    def is_scanning(self) -> bool:
        if self._scan_lock.locked():
            return True
        return self._active_scan_task is not None and not self._active_scan_task.done()

    @property
    def rate_limit_cooldown_until_utc(self) -> datetime | None:
        return self._rate_limit_cooldown_until_utc

    async def ensure_ready(self) -> None:
        if not self._schema_ready:
            await ensure_radar_schema(self._store)
            self._schema_ready = True

    async def stop(self) -> None:
        """Cancel and await any active background radar scan task cleanly (B.3)."""
        task = self._active_scan_task
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._active_scan_task = None

    def _resolve_universe(self, scope: RadarScanScope) -> tuple[Symbol, ...]:
        if scope == "tier1":
            return (
                self._tier1_override
                if self._tier1_override is not None
                else build_default_tier1_symbols()
            )
        if self._catalog_override is not None:
            if scope == "kr":
                override_kr = [s for s in self._catalog_override if s.exchange.is_domestic_kr]
                return tuple(dict.fromkeys([*US_BELLWETHER_SYMBOLS, *override_kr]))
            if scope == "us":
                return tuple(s for s in self._catalog_override if s.exchange.is_us)
            return self._catalog_override
        if scope == "kr":
            # Include US bellwethers so spillover can still be evaluated from cache/bars.
            catalog_kr = build_catalog_symbols("kr")
            return tuple(dict.fromkeys([*US_BELLWETHER_SYMBOLS, *catalog_kr]))
        if scope == "us":
            return build_catalog_symbols("us")
        # Full scope: Tier 1 first, then remaining catalog symbols.
        tier1 = build_default_tier1_symbols()
        full = build_catalog_symbols("all")
        return tuple(dict.fromkeys([*tier1, *full]))

    def trigger_background_scan(
        self,
        *,
        scope: RadarScanScope = "tier1",
        refresh: bool = False,
    ) -> RadarScanTriggerResponse:
        """Start an async scan task or coalesce duplicate clicks while a scan is active."""
        if self.is_scanning:
            return RadarScanTriggerResponse(
                accepted=True,
                coalesced=True,
                scope=scope,
                message="스캔이 이미 진행 중입니다. 완료 후 최신 브리핑이 반영됩니다.",
            )
        task = asyncio.create_task(
            self.run_scan(scope=scope, refresh=refresh),
            name=f"signalloom-radar-scan-{scope}",
        )
        self._active_scan_task = task

        def _cleanup(done_task: asyncio.Task[RadarScanSummary]) -> None:
            if self._active_scan_task is done_task:
                self._active_scan_task = None
            with contextlib.suppress(asyncio.CancelledError):
                exc = done_task.exception()
                if exc is not None:
                    logger.error("Background radar scan failed: %s", exc)

        task.add_done_callback(_cleanup)
        return RadarScanTriggerResponse(
            accepted=True,
            coalesced=False,
            scope=scope,
            message="시장 스캔을 시작했습니다.",
        )

    async def run_scan(
        self,
        *,
        scope: RadarScanScope = "tier1",
        refresh: bool = False,
        now_utc: datetime | None = None,
    ) -> RadarScanSummary:
        """Run a single-flight incremental Market Radar scan with fail-soft rate-limit fallback."""
        await self.ensure_ready()
        async with self._scan_lock:
            now = (now_utc or datetime.now(UTC)).astimezone(UTC)
            scan_id = f"radar-{now.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
            universe = self._resolve_universe(scope)

            cache_hits = 0
            broker_fetches = 0
            symbols_scored = 0
            symbols_skipped = 0
            rate_limited = False
            errors: list[str] = []

            bars_by_symbol: dict[str, tuple[OHLCVBar, ...]] = {}
            in_cooldown = (
                self._rate_limit_cooldown_until_utc is not None
                and now < self._rate_limit_cooldown_until_utc
            )
            if in_cooldown:
                rate_limited = True

            for sym in universe:
                bars: tuple[OHLCVBar, ...] = ()
                if in_cooldown:
                    rows = await self._store.list_daily_bars(
                        sym, as_of_utc=now, limit=self._bar_limit
                    )
                    bars = _rows_to_ohlcv_bars(rows)
                    if bars:
                        cache_hits += 1
                else:
                    try:
                        fetched_bars, source = await self._market_data.get_daily_bars(
                            sym,
                            as_of_utc=now,
                            limit=self._bar_limit,
                            refresh=refresh,
                        )
                        bars = fetched_bars
                        if source == "cache":
                            cache_hits += 1
                        else:
                            broker_fetches += 1
                            if (
                                self._mode == TradingMode.PAPER
                                and self._paper_fetch_delay > Decimal("0")
                            ):
                                await asyncio.sleep(float(self._paper_fetch_delay))
                    except BrokerRateLimitError as exc:
                        rate_limited = True
                        in_cooldown = True
                        self._rate_limit_cooldown_until_utc = now + self._cooldown_delta
                        errors.append(f"rate_limit({sym.canonical}): {exc}")
                        logger.warning(
                            "Market Radar hit broker rate limit on %s; entering cooldown until %s",
                            sym.canonical,
                            self._rate_limit_cooldown_until_utc.isoformat(),
                        )
                        rows = await self._store.list_daily_bars(
                            sym, as_of_utc=now, limit=self._bar_limit
                        )
                        bars = _rows_to_ohlcv_bars(rows)
                        if bars:
                            cache_hits += 1
                    except BrokerUnavailableError as exc:
                        errors.append(f"unavailable({sym.canonical}): {exc}")
                        logger.warning(
                            "Market Radar broker unavailable on %s; falling back to cache: %s",
                            sym.canonical,
                            exc,
                        )
                        rows = await self._store.list_daily_bars(
                            sym, as_of_utc=now, limit=self._bar_limit
                        )
                        bars = _rows_to_ohlcv_bars(rows)
                        if bars:
                            cache_hits += 1

                if bars:
                    bars_by_symbol[sym.canonical] = bars

            collected_signals: list[RadarSignal] = []
            evidence_to_save: dict[str, EvidenceSnapshot] = {}

            us_bars: dict[str, tuple[OHLCVBar, ...]] = {}
            kr_bars: dict[str, tuple[OHLCVBar, ...]] = {}

            for sym in universe:
                sym_bars = bars_by_symbol.get(sym.canonical, ())
                if sym.exchange.is_us:
                    if sym_bars:
                        us_bars[sym.canonical] = sym_bars
                elif sym_bars:
                    kr_bars[sym.canonical] = sym_bars

                # For scope="kr", skip emitting US technical signals (US bellwethers are only for spillover).
                if scope == "kr" and sym.exchange.is_us:
                    continue

                if len(sym_bars) < 21:
                    symbols_skipped += 1
                    continue

                symbols_scored += 1
                scored_pairs = score_symbol_bars(sym, sym_bars, as_of_utc=now)
                for sig, ev in scored_pairs:
                    collected_signals.append(sig)
                    evidence_to_save[ev.evidence_hash] = ev

            # Evaluate US -> KR spillover using all available US bellwether & KR bars.
            bellwethers, spillover_pairs = evaluate_us_kr_spillover(
                us_bars_by_symbol=us_bars,
                kr_bars_by_symbol=kr_bars,
                as_of_utc=now,
            )
            if scope != "us":
                for sig, ev in spillover_pairs:
                    collected_signals.append(sig)
                    evidence_to_save[ev.evidence_hash] = ev

            sorted_signals = sort_radar_signals(collected_signals)

            for ev in evidence_to_save.values():
                await self._store.save_evidence_snapshot(ev)

            completed_at = datetime.now(UTC) if now_utc is None else now
            status_val: RadarScanStatus
            if rate_limited:
                status_val = "degraded_rate_limit"
            elif errors and broker_fetches == 0 and symbols_scored == 0:
                status_val = "degraded_error"
            else:
                status_val = "completed"

            summary = RadarScanSummary(
                scan_id=scan_id,
                scope=scope,
                status=status_val,
                started_at_utc=now,
                completed_at_utc=completed_at,
                symbols_targeted=len(universe),
                symbols_scored=symbols_scored,
                symbols_skipped=symbols_skipped,
                signals_found=len(sorted_signals),
                cache_hits=cache_hits,
                broker_fetches=broker_fetches,
                rate_limited=rate_limited,
                error_message="; ".join(errors[:3])[:500],
            )
            await self._persist_scan(summary, bellwethers, sorted_signals)
            return summary

    async def _persist_scan(
        self,
        summary: RadarScanSummary,
        bellwethers: Sequence[BellwetherQuote],
        signals: Sequence[RadarSignal],
    ) -> None:
        conn = self._store._require_conn()
        bellwethers_json = json.dumps(
            [b.model_dump(mode="json") for b in bellwethers],
            ensure_ascii=False,
        )
        await conn.execute(
            """
            INSERT OR REPLACE INTO radar_scans (
                scan_id, scope, status, started_at_utc, completed_at_utc,
                symbols_targeted, symbols_scored, symbols_skipped, signals_found,
                cache_hits, broker_fetches, rate_limited, error_message, bellwethers_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                summary.scan_id,
                summary.scope,
                summary.status,
                summary.started_at_utc.astimezone(UTC).isoformat(),
                (
                    summary.completed_at_utc.astimezone(UTC).isoformat()
                    if summary.completed_at_utc is not None
                    else None
                ),
                summary.symbols_targeted,
                summary.symbols_scored,
                summary.symbols_skipped,
                summary.signals_found,
                summary.cache_hits,
                summary.broker_fetches,
                1 if summary.rate_limited else 0,
                summary.error_message,
                bellwethers_json,
            ),
        )
        created_iso = summary.started_at_utc.astimezone(UTC).isoformat()
        if signals:
            await conn.executemany(
                """
                INSERT OR REPLACE INTO radar_signals (
                    scan_id, evidence_hash, symbol, market, signal_kind,
                    score, popular_rank, is_stale, payload_json, created_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        summary.scan_id,
                        sig.evidence_hash,
                        sig.symbol.canonical,
                        sig.market,
                        sig.signal_kind,
                        str(sig.score),
                        popular_rank_for(sig.symbol),
                        1 if sig.is_stale else 0,
                        sig.model_dump_json(),
                        created_iso,
                    )
                    for sig in signals
                ],
            )
        await conn.commit()

    async def get_latest_briefing(
        self,
        *,
        market: RadarMarketFilter = "all",
        signal_kind: RadarSignalKind | None = None,
        limit: int = 30,
        now_utc: datetime | None = None,
    ) -> RadarBriefingResponse:
        """Read the latest persisted Market Radar briefing purely from SQLite."""
        await self.ensure_ready()
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        bounded_limit = max(1, min(limit, 100))
        conn = self._store._require_conn()

        async with conn.execute(
            """
            SELECT * FROM radar_scans
            ORDER BY started_at_utc DESC
            LIMIT 1
            """
        ) as cur:
            scan_row = await cur.fetchone()

        if scan_row is None:
            return RadarBriefingResponse(
                generated_at_utc=now,
                scan=None,
                is_scanning=self.is_scanning,
                bellwethers=(),
                signals=(),
                total_signals=0,
            )

        scan_summary = RadarScanSummary(
            scan_id=str(scan_row["scan_id"]),
            scope=cast(RadarScanScope, str(scan_row["scope"])),
            status=cast(RadarScanStatus, str(scan_row["status"])),
            started_at_utc=datetime.fromisoformat(str(scan_row["started_at_utc"])),
            completed_at_utc=(
                datetime.fromisoformat(str(scan_row["completed_at_utc"]))
                if scan_row["completed_at_utc"] is not None
                else None
            ),
            symbols_targeted=int(scan_row["symbols_targeted"]),
            symbols_scored=int(scan_row["symbols_scored"]),
            symbols_skipped=int(scan_row["symbols_skipped"]),
            signals_found=int(scan_row["signals_found"]),
            cache_hits=int(scan_row["cache_hits"]),
            broker_fetches=int(scan_row["broker_fetches"]),
            rate_limited=bool(scan_row["rate_limited"]),
            error_message=str(scan_row["error_message"]),
        )

        raw_bellwethers = json.loads(str(scan_row["bellwethers_json"]))
        bellwethers = tuple(BellwetherQuote.model_validate(item) for item in raw_bellwethers)

        clauses = ["scan_id = ?"]
        params: list[object] = [scan_summary.scan_id]
        if market == "kr":
            clauses.append("market = 'kr'")
        elif market == "us":
            clauses.append("market = 'us'")
        elif market == "spillover":
            clauses.append("signal_kind = 'us_kr_spillover'")
        if signal_kind is not None:
            clauses.append("signal_kind = ?")
            params.append(signal_kind)

        where_sql = " AND ".join(clauses)
        async with conn.execute(
            f"SELECT payload_json FROM radar_signals WHERE {where_sql}",
            params,
        ) as cur:
            sig_rows = await cur.fetchall()

        all_matching = sort_radar_signals(
            RadarSignal.model_validate_json(str(r["payload_json"])) for r in sig_rows
        )
        return RadarBriefingResponse(
            generated_at_utc=now,
            scan=scan_summary,
            is_scanning=self.is_scanning,
            bellwethers=bellwethers,
            signals=tuple(all_matching[:bounded_limit]),
            total_signals=len(all_matching),
        )

    def _format_briefing_alert(
        self,
        *,
        title: str,
        briefing: RadarBriefingResponse,
        now_utc: datetime,
    ) -> AlertEvent:
        lines: list[str] = []
        if briefing.bellwethers:
            top_bw = briefing.bellwethers[:4]
            bw_summary = ", ".join(
                f"{b.name_ko} {format_pct_str(b.change_1d_pct)}%" for b in top_bw
            )
            lines.append(f"간밤 미국 주요 지표: {bw_summary}")

        if not briefing.signals:
            lines.append("오늘은 기준을 통과한 주요 신호가 없는 조용한 장세입니다.")
        else:
            lines.append(f"탐지된 기회 신호 {briefing.total_signals}건 (상위 {min(5, len(briefing.signals))}건):")
            for idx, sig in enumerate(briefing.signals[:5], start=1):
                stale_tag = " [지연]" if sig.is_stale else ""
                lines.append(
                    f"{idx}. [{sig.score}점] {sig.headline_ko}{stale_tag}"
                )

        details: dict[str, str] = {
            "total_signals": str(briefing.total_signals),
            "scan_id": briefing.scan.scan_id if briefing.scan else "none",
            "scan_status": briefing.scan.status if briefing.scan else "idle",
        }
        return AlertEvent(
            kind="radar_briefing",
            severity=AlertSeverity.INFO,
            title=title,
            message="\n".join(lines)[:2000],
            details=details,
            occurred_at_utc=now_utc.astimezone(UTC),
        )

    async def _claim_delivery(
        self,
        *,
        session_key: str,
        trading_date: str,
        scan_id: str | None,
        signals_count: int,
        delivered_at_utc: datetime,
    ) -> bool:
        conn = self._store._require_conn()
        cur = await conn.execute(
            """
            INSERT OR IGNORE INTO radar_briefing_deliveries (
                session_key, trading_date, scan_id, signals_count, delivered_at_utc
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                session_key,
                trading_date,
                scan_id,
                signals_count,
                delivered_at_utc.astimezone(UTC).isoformat(),
            ),
        )
        await conn.commit()
        return cur.rowcount == 1

    async def tick_scheduled_work(
        self,
        *,
        now_utc: datetime | None = None,
    ) -> list[str]:
        """Deliver DST-aware 08:30 KST and 08:30 ET pre-market briefings once per session date."""
        await self.ensure_ready()
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        delivered_sessions: list[str] = []

        async with self._briefing_lock:
            # 1. KR Pre-Open Briefing: 08:30 <= KST < 09:00 on weekdays
            kr_local = now.astimezone(KR_TZ)
            if kr_local.weekday() < 5 and _KR_BRIEFING_START <= kr_local.time() < _KR_BRIEFING_END:
                kr_date = kr_local.date().isoformat()
                briefing = await self.get_latest_briefing(market="all", limit=5, now_utc=now)
                claimed = await self._claim_delivery(
                    session_key="kr_preopen",
                    trading_date=kr_date,
                    scan_id=briefing.scan.scan_id if briefing.scan else None,
                    signals_count=briefing.total_signals,
                    delivered_at_utc=now,
                )
                if claimed:
                    event = self._format_briefing_alert(
                        title=f"국장 모닝 레이더 브리핑 ({kr_date} 08:30 KST)",
                        briefing=briefing,
                        now_utc=now,
                    )
                    await self._notifier.send(event)
                    delivered_sessions.append(f"kr_preopen:{kr_date}")

            # 2. US Pre-Open Briefing: 08:30 <= ET < 09:30 on weekdays (DST-aware via ZoneInfo)
            us_local = now.astimezone(US_TZ)
            if us_local.weekday() < 5 and _US_BRIEFING_START <= us_local.time() < _US_BRIEFING_END:
                us_date = us_local.date().isoformat()
                briefing = await self.get_latest_briefing(market="us", limit=5, now_utc=now)
                claimed = await self._claim_delivery(
                    session_key="us_preopen",
                    trading_date=us_date,
                    scan_id=briefing.scan.scan_id if briefing.scan else None,
                    signals_count=briefing.total_signals,
                    delivered_at_utc=now,
                )
                if claimed:
                    tz_abbr = us_local.tzname() or "ET"
                    event = self._format_briefing_alert(
                        title=f"미장 개장 전 레이더 브리핑 ({us_date} 08:30 {tz_abbr})",
                        briefing=briefing,
                        now_utc=now,
                    )
                    await self._notifier.send(event)
                    delivered_sessions.append(f"us_preopen:{us_date}")

        return delivered_sessions

    async def send_test_briefing(
        self,
        *,
        now_utc: datetime | None = None,
    ) -> RadarBriefingDeliveryResult:
        """Dispatch the latest briefing immediately to the configured Notifier."""
        await self.ensure_ready()
        now = (now_utc or datetime.now(UTC)).astimezone(UTC)
        briefing = await self.get_latest_briefing(market="all", limit=5, now_utc=now)
        event = self._format_briefing_alert(
            title="SignalLoom Market Radar 테스트 브리핑",
            briefing=briefing,
            now_utc=now,
        )
        channel_count = (
            len(self._notifier.channels)
            if isinstance(self._notifier, CompositeNotifier | DurableOutboxNotifier)
            else 1
        )
        if channel_count == 0:
            return RadarBriefingDeliveryResult(
                sent=False,
                message="설정된 알림 채널이 없어 브리핑을 보내지 않았습니다.",
            )
        await self._notifier.send(event)
        return RadarBriefingDeliveryResult(
            sent=True,
            channel_count=channel_count,
            signals_included=len(briefing.signals),
            message="최신 레이더 브리핑을 알림 채널로 전송했습니다.",
        )
