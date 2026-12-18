"""Canonical Smart Money disclosure models and SQLite WAL cache helpers (B.2, G.5, G.6)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.backtest.models import EquityPoint, SimulatedFill
from app.db.store import StateStore
from app.domain.models import Currency, Exchange, Symbol
from app.workflow.models import OHLCVBar

DisclosureSource = Literal[
    "sec_13f",
    "sec_form4",
    "opendart_major",
    "opendart_insider",
]

SmartMoneyDataOrigin = Literal[
    "live_api",
    "sqlite_cache",
    "curated_snapshot",
    "unconfigured",
]

SmartMoneyActionCode = Literal[
    "P",
    "MAJOR_ADD",
    "INSIDER_BUY",
    "13F_NEW",
    "13F_ADD",
]

_KR_TZ = ZoneInfo("Asia/Seoul")
_US_TZ = ZoneInfo("America/New_York")

SMART_MONEY_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS smart_money_filings (
    event_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    ticker TEXT NOT NULL,
    exchange TEXT NOT NULL,
    filed_at_utc TEXT NOT NULL,
    amount_sort TEXT NOT NULL DEFAULT '0',
    payload_json TEXT NOT NULL,
    fetched_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_smart_money_source_filed
    ON smart_money_filings (source, filed_at_utc DESC);

CREATE INDEX IF NOT EXISTS idx_smart_money_source_ticker
    ON smart_money_filings (source, ticker, filed_at_utc DESC);
"""


def require_utc(value: datetime) -> datetime:
    """Validate and normalize any timestamp to timezone-aware UTC (B.2)."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware (UTC recommended).")
    return value.astimezone(UTC)


def exchange_local_date(exchange: Exchange, ts_utc: datetime) -> date:
    """Return the exchange-local trading calendar date for a UTC timestamp."""
    tz = _KR_TZ if exchange.is_domestic_kr else _US_TZ
    return ts_utc.astimezone(tz).date()


def compute_disclosure_lag_days(
    *,
    exchange: Exchange,
    trade_date_iso: str,
    filed_at_utc: datetime,
) -> int:
    """Compute non-negative calendar day lag between trade_date and exchange-local filed date."""
    try:
        trade_d = date.fromisoformat(trade_date_iso)
    except ValueError:
        return 0
    filed_d = exchange_local_date(exchange, filed_at_utc)
    return max(0, (filed_d - trade_d).days)


def compute_cluster_counts(
    events: Sequence[SmartMoneyEvent],
    *,
    window_days: int = 14,
) -> list[SmartMoneyEvent]:
    """Count distinct actors buying the same symbol within +/- window_days of each filing."""
    if not events:
        return []
    by_symbol: dict[str, list[SmartMoneyEvent]] = {}
    for ev in events:
        by_symbol.setdefault(ev.symbol.canonical, []).append(ev)

    window = timedelta(days=max(1, window_days))
    updated: list[SmartMoneyEvent] = []
    for ev in events:
        peers = by_symbol.get(ev.symbol.canonical, ())
        distinct_actors = {
            peer.actor_name.strip().upper()
            for peer in peers
            if abs(peer.filed_at_utc - ev.filed_at_utc) <= window
        }
        cluster = max(1, len(distinct_actors))
        if cluster != ev.cluster_count:
            updated.append(ev.model_copy(update={"cluster_count": cluster}))
        else:
            updated.append(ev)
    return updated


class SmartMoneyEvent(BaseModel):
    """Normalized insider, major-shareholder, or 13F institutional buy disclosure (G.6, B.2)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: str = Field(min_length=1, max_length=128)
    source: DisclosureSource
    data_origin: SmartMoneyDataOrigin
    symbol: Symbol
    name_ko: str = Field(min_length=1, max_length=128)
    name_en: str = Field(min_length=1, max_length=128)
    actor_name: str = Field(min_length=1, max_length=128)
    actor_role: str = Field(default="", max_length=128)
    action_code: SmartMoneyActionCode
    currency: Currency
    shares: Decimal = Field(gt=Decimal("0"))
    price: Decimal | None = Field(default=None, gt=Decimal("0"))
    amount: Decimal | None = Field(default=None, ge=Decimal("0"))
    ownership_delta_pct: Decimal | None = None
    post_transaction_shares: Decimal | None = Field(default=None, ge=Decimal("0"))
    trade_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    filed_at_utc: datetime
    disclosure_lag_days: int = Field(ge=0)
    cluster_count: int = Field(default=1, ge=1)
    accession_no: str = Field(min_length=1, max_length=64)
    filing_url: str = Field(min_length=1, max_length=512)
    note: str = Field(default="", max_length=512)

    @field_validator("filed_at_utc")
    @classmethod
    def _check_filed_tz(cls, v: datetime) -> datetime:
        return require_utc(v)


class SmartMoneyFeedResponse(BaseModel):
    """Read-only feed envelope for SEC Form 4 or Korean OpenDART buy disclosures."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    source: Literal["sec_form4", "opendart"]
    configured: bool = True
    data_origin: SmartMoneyDataOrigin
    items: tuple[SmartMoneyEvent, ...] = ()
    total: int = Field(default=0, ge=0)
    fetched_at_utc: datetime
    notice: str = Field(default="", max_length=512)

    @field_validator("fetched_at_utc")
    @classmethod
    def _check_fetched_tz(cls, v: datetime) -> datetime:
        return require_utc(v)


class DisclosureTradeAudit(BaseModel):
    """Per-disclosure execution audit proving strictly post-disclosure T+1 open entry."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: str = Field(min_length=1, max_length=128)
    source: DisclosureSource
    symbol: Symbol
    name_ko: str = Field(min_length=1, max_length=128)
    actor_name: str = Field(min_length=1, max_length=128)
    trade_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    filed_at_utc: datetime
    disclosure_lag_days: int = Field(ge=0)
    status: Literal["filled", "skipped_no_bars", "skipped_insufficient_cash", "rejected"]
    entry_date: str | None = None
    entry_filled_at_utc: datetime | None = None
    entry_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    exit_date: str | None = None
    exit_filled_at_utc: datetime | None = None
    exit_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    quantity: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    pre_filing_drift_pct: Decimal | None = None
    trade_return_pct: Decimal | None = None
    benchmark_return_pct: Decimal | None = None
    reason: str = Field(default="", max_length=512)

    @field_validator("filed_at_utc")
    @classmethod
    def _check_filed_tz(cls, v: datetime) -> datetime:
        return require_utc(v)

    @field_validator("entry_filled_at_utc", "exit_filled_at_utc")
    @classmethod
    def _check_optional_tz(cls, v: datetime | None) -> datetime | None:
        return require_utc(v) if v is not None else None


class DisclosureTimeMachineRequest(BaseModel):
    """HTTP request payload for running a zero-lookahead T+1 disclosure replay."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    events: tuple[SmartMoneyEvent, ...] = Field(min_length=1, max_length=25)
    horizon_days: int = Field(default=90, ge=5, le=730)
    bars: tuple[OHLCVBar, ...] = ()
    benchmark_bars: tuple[OHLCVBar, ...] = ()
    initial_cash_krw: Decimal = Field(default=Decimal("10000000"), gt=Decimal("0"))
    initial_cash_usd: Decimal = Field(default=Decimal("10000"), gt=Decimal("0"))
    run_id: str | None = Field(default=None, min_length=1, max_length=64)


class DisclosureTimeMachineResult(BaseModel):
    """Deterministic zero-lookahead T+1 disclosure backtest summary and audit trail."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str = Field(min_length=1, max_length=64)
    currency: Currency
    benchmark_symbol: Symbol
    horizon_days: int = Field(ge=5, le=730)
    total_events: int = Field(ge=0)
    executed_events: int = Field(ge=0)
    skipped_events: int = Field(ge=0)
    pre_filing_drift_pct: Decimal | None = None
    strategy_return_pct: Decimal
    benchmark_return_pct: Decimal | None = None
    alpha_pct: Decimal | None = None
    max_drawdown_pct: Decimal
    lag_erased_alpha: bool
    equity_curve: tuple[EquityPoint, ...] = ()
    fills: tuple[SimulatedFill, ...] = ()
    audits: tuple[DisclosureTradeAudit, ...] = ()
    computed_at_utc: datetime

    @field_validator("computed_at_utc")
    @classmethod
    def _check_computed_tz(cls, v: datetime) -> datetime:
        return require_utc(v)


async def ensure_smart_money_schema(store: StateStore) -> None:
    """Create the smart_money_filings SQLite table and indexes idempotently."""
    conn = store._require_conn()
    await conn.executescript(SMART_MONEY_SCHEMA_SQL)
    await conn.commit()


async def upsert_smart_money_filings(
    store: StateStore,
    events: Sequence[SmartMoneyEvent],
    *,
    fetched_at_utc: datetime | None = None,
) -> None:
    """Persist normalized SmartMoneyEvent rows into SQLite WAL cache."""
    if not events:
        return
    await ensure_smart_money_schema(store)
    conn = store._require_conn()
    fetched_iso = require_utc(fetched_at_utc or datetime.now(UTC)).isoformat()
    rows = [
        (
            ev.event_id,
            ev.source,
            ev.symbol.ticker,
            ev.symbol.exchange.value,
            ev.filed_at_utc.astimezone(UTC).isoformat(),
            str(ev.amount if ev.amount is not None else Decimal("0")),
            ev.model_dump_json(),
            fetched_iso,
        )
        for ev in events
    ]
    await conn.executemany(
        """
        INSERT INTO smart_money_filings (
            event_id,
            source,
            ticker,
            exchange,
            filed_at_utc,
            amount_sort,
            payload_json,
            fetched_at_utc
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(event_id) DO UPDATE SET
            source = excluded.source,
            ticker = excluded.ticker,
            exchange = excluded.exchange,
            filed_at_utc = excluded.filed_at_utc,
            amount_sort = excluded.amount_sort,
            payload_json = excluded.payload_json,
            fetched_at_utc = excluded.fetched_at_utc
        """,
        rows,
    )
    await conn.commit()


async def query_smart_money_filings(
    store: StateStore,
    *,
    sources: Sequence[DisclosureSource],
    ticker: str | None = None,
    min_amount: Decimal | None = None,
    max_age_seconds: int | None = None,
    limit: int = 40,
    now_utc: datetime | None = None,
) -> tuple[list[SmartMoneyEvent], datetime | None]:
    """Query cached SmartMoneyEvent rows matching sources/ticker/min_amount within TTL."""
    if not sources:
        return ([], None)
    await ensure_smart_money_schema(store)
    conn = store._require_conn()
    now = require_utc(now_utc or datetime.now(UTC))

    placeholders = ",".join("?" for _ in sources)
    params: list[str] = list(sources)
    where_clauses = [f"source IN ({placeholders})"]
    if ticker:
        where_clauses.append("ticker = ?")
        params.append(ticker.strip().upper())

    where_sql = " AND ".join(where_clauses)
    async with conn.execute(
        f"""
        SELECT payload_json, fetched_at_utc
        FROM smart_money_filings
        WHERE {where_sql}
        ORDER BY filed_at_utc DESC
        """,
        params,
    ) as cur:
        raw_rows = await cur.fetchall()

    if not raw_rows:
        return ([], None)

    newest_fetched: datetime | None = None
    valid_events: list[SmartMoneyEvent] = []
    for row in raw_rows:
        fetched = datetime.fromisoformat(str(row["fetched_at_utc"])).astimezone(UTC)
        if newest_fetched is None or fetched > newest_fetched:
            newest_fetched = fetched
        if max_age_seconds is not None and (now - fetched).total_seconds() > max_age_seconds:
            continue
        event = SmartMoneyEvent.model_validate_json(str(row["payload_json"]))
        if (
            min_amount is not None
            and min_amount > Decimal("0")
            and (event.amount is None or event.amount < min_amount)
        ):
            continue
        valid_events.append(event.model_copy(update={"data_origin": "sqlite_cache"}))

    if max_age_seconds is not None and newest_fetched is not None and (now - newest_fetched).total_seconds() > max_age_seconds:
        return ([], newest_fetched)

    bounded = max(1, min(limit, 100))
    valid_events.sort(key=lambda e: e.filed_at_utc, reverse=True)
    return (valid_events[:bounded], newest_fetched)
