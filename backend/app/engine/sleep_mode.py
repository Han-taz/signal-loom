"""Sleep Mode night shield models, SQLite persistence, and deterministic guard (B.1, B.2, G.5, G.6)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, datetime, time, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Literal, cast

import aiosqlite
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.db.store import StateStore
from app.domain.models import Currency, Exchange, OrderIntent, OrderSide, Symbol
from app.domain.receipts import DecisionOutcome, ReasonCode
from app.engine.macro_calendar import (
    KST,
    MACRO_CALENDAR_VERSION,
    NY_TZ,
    CalendarHealth,
    MacroEventKind,
    MacroEventSource,
    compute_calendar_health,
    get_builtin_macro_releases,
)
from app.engine.market_hours import is_regular_market_open

SleepScheduleMode = Literal["us_market_auto", "custom_kst"]
SleepActionPolicy = Literal["cap_size", "block_all"]
SleepTargetMarkets = Literal["us_only", "all_markets"]
SleepEffectiveState = Literal["off", "armed", "active_sleep", "active_blackout"]
SleepGuardAction = Literal["allow", "cap", "block"]

_HHMM_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")

SLEEP_MODE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sleep_mode_config (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    enabled INTEGER NOT NULL,
    schedule_mode TEXT NOT NULL,
    start_kst TEXT NOT NULL,
    end_kst TEXT NOT NULL,
    target_markets TEXT NOT NULL,
    action_policy TEXT NOT NULL,
    buy_size_multiplier TEXT NOT NULL,
    macro_blackout_enabled INTEGER NOT NULL,
    digest_hour_kst INTEGER NOT NULL,
    digest_minute_kst INTEGER NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS macro_events (
    event_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    scheduled_at_utc TEXT NOT NULL,
    pre_minutes INTEGER NOT NULL,
    post_minutes INTEGER NOT NULL,
    enabled INTEGER NOT NULL,
    source TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_macro_events_scheduled
    ON macro_events (scheduled_at_utc ASC);

CREATE TABLE IF NOT EXISTS sleep_digests (
    kst_date TEXT PRIMARY KEY,
    digest_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    notified INTEGER NOT NULL DEFAULT 0,
    calendar_warned INTEGER NOT NULL DEFAULT 0,
    generated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sleep_digests_generated
    ON sleep_digests (generated_at_utc DESC);
"""


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware (UTC recommended).")
    return value.astimezone(UTC)


def _validate_hhmm(value: str) -> str:
    cleaned = value.strip()
    if not _HHMM_RE.match(cleaned):
        raise ValueError(f"Expected 24-hour HH:MM time string, got {value!r}.")
    return cleaned


def _parse_hhmm(value: str) -> time:
    hh_str, mm_str = value.split(":", 1)
    return time(int(hh_str), int(mm_str))


class MacroEvent(BaseModel):
    """Scheduled macroeconomic announcement defining a BUY blackout window."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: str = Field(min_length=1, max_length=64)
    kind: MacroEventKind
    title: str = Field(min_length=1, max_length=160)
    scheduled_at_utc: datetime
    pre_minutes: int = Field(default=30, ge=0, le=240)
    post_minutes: int = Field(default=60, ge=0, le=240)
    enabled: bool = True
    source: MacroEventSource = "custom"

    @field_validator("scheduled_at_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)

    @property
    def blackout_start_utc(self) -> datetime:
        return self.scheduled_at_utc - timedelta(minutes=self.pre_minutes)

    @property
    def blackout_end_utc(self) -> datetime:
        return self.scheduled_at_utc + timedelta(minutes=self.post_minutes)


class SleepModeConfig(BaseModel):
    """Persisted Sleep Mode configuration (disabled by default; G.5, G.6)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = False
    schedule_mode: SleepScheduleMode = "us_market_auto"
    start_kst: str = "23:00"
    end_kst: str = "06:30"
    target_markets: SleepTargetMarkets = "us_only"
    action_policy: SleepActionPolicy = "cap_size"
    buy_size_multiplier: Decimal = Field(
        default=Decimal("0.50"),
        ge=Decimal("0"),
        le=Decimal("1"),
    )
    macro_blackout_enabled: bool = True
    digest_hour_kst: int = Field(default=7, ge=0, le=23)
    digest_minute_kst: int = Field(default=30, ge=0, le=59)
    updated_at_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("start_kst", "end_kst")
    @classmethod
    def _check_hhmm(cls, v: str) -> str:
        return _validate_hhmm(v)

    @field_validator("updated_at_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)

    @model_validator(mode="after")
    def _check_non_degenerate_window(self) -> SleepModeConfig:
        if self.start_kst == self.end_kst:
            raise ValueError("start_kst and end_kst must differ to define a non-empty window.")
        return self


class SleepModeConfigUpdateRequest(BaseModel):
    """HTTP payload for updating SleepModeConfig."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = False
    schedule_mode: SleepScheduleMode = "us_market_auto"
    start_kst: str = "23:00"
    end_kst: str = "06:30"
    target_markets: SleepTargetMarkets = "us_only"
    action_policy: SleepActionPolicy = "cap_size"
    buy_size_multiplier: Decimal = Field(
        default=Decimal("0.50"),
        ge=Decimal("0"),
        le=Decimal("1"),
    )
    macro_blackout_enabled: bool = True
    digest_hour_kst: int = Field(default=7, ge=0, le=23)
    digest_minute_kst: int = Field(default=30, ge=0, le=59)

    @field_validator("start_kst", "end_kst")
    @classmethod
    def _check_hhmm(cls, v: str) -> str:
        return _validate_hhmm(v)

    @model_validator(mode="after")
    def _check_non_degenerate_window(self) -> SleepModeConfigUpdateRequest:
        if self.start_kst == self.end_kst:
            raise ValueError("start_kst and end_kst must differ to define a non-empty window.")
        return self

    def to_config(self, *, updated_at_utc: datetime | None = None) -> SleepModeConfig:
        return SleepModeConfig(
            enabled=self.enabled,
            schedule_mode=self.schedule_mode,
            start_kst=self.start_kst,
            end_kst=self.end_kst,
            target_markets=self.target_markets,
            action_policy=self.action_policy,
            buy_size_multiplier=self.buy_size_multiplier,
            macro_blackout_enabled=self.macro_blackout_enabled,
            digest_hour_kst=self.digest_hour_kst,
            digest_minute_kst=self.digest_minute_kst,
            updated_at_utc=updated_at_utc or datetime.now(UTC),
        )


class MacroEventCreateRequest(BaseModel):
    """Create a custom MacroEvent or toggle an existing event's enabled state."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: str | None = Field(default=None, min_length=1, max_length=64)
    kind: MacroEventKind = "CUSTOM"
    title: str | None = Field(default=None, min_length=1, max_length=160)
    scheduled_at_utc: datetime | None = None
    pre_minutes: int = Field(default=30, ge=0, le=240)
    post_minutes: int = Field(default=60, ge=0, le=240)
    enabled: bool = True

    @field_validator("scheduled_at_utc")
    @classmethod
    def _check_tz(cls, v: datetime | None) -> datetime | None:
        return _require_utc(v) if v is not None else None

    @property
    def is_toggle_only(self) -> bool:
        return (
            self.event_id is not None
            and self.title is None
            and self.scheduled_at_utc is None
        )

    @model_validator(mode="after")
    def _check_create_or_toggle(self) -> MacroEventCreateRequest:
        if self.is_toggle_only:
            return self
        if self.title is None or self.scheduled_at_utc is None:
            raise ValueError(
                "Provide either (event_id, enabled) to toggle an existing event, "
                "or (title, scheduled_at_utc) to create a custom macro event."
            )
        return self


class SleepModeRuntimeStatus(BaseModel):
    """Derived runtime snapshot computed from config, calendar, and current clock (G.3)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    now_utc: datetime
    now_kst_iso: str
    now_ny_iso: str
    is_sleep_window_active: bool
    window_reason: str
    active_blackout_event: MacroEvent | None = None
    effective_state: SleepEffectiveState
    calendar_health: CalendarHealth
    calendar_version: str = MACRO_CALENDAR_VERSION
    calendar_coverage_end_utc: datetime | None = None
    next_macro_events: tuple[MacroEvent, ...] = ()

    @field_validator("now_utc")
    @classmethod
    def _check_required_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)

    @field_validator("calendar_coverage_end_utc")
    @classmethod
    def _check_optional_tz(cls, v: datetime | None) -> datetime | None:
        return _require_utc(v) if v is not None else None


class SleepGuardDecision(BaseModel):
    """Deterministic Sleep Mode verdict for a single OrderIntent."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    action: SleepGuardAction
    effective_quantity: Decimal = Field(ge=Decimal("0"))
    original_quantity: Decimal = Field(gt=Decimal("0"))
    outcome: DecisionOutcome | None = None
    reason_code: ReasonCode | None = None
    reason_detail: str = Field(default="", max_length=256)
    multiplier_applied: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("1"))
    active_event: MacroEvent | None = None
    window_reason: str = ""


class SleepModeStatusResponse(BaseModel):
    """API response bundling Sleep Mode configuration, live status, and macro events."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    config: SleepModeConfig
    status: SleepModeRuntimeStatus
    events: tuple[MacroEvent, ...] = ()


class SleepDigestReceiptRow(BaseModel):
    """Single overnight protected/capped BUY receipt with morning quote counterfactual."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    receipt_id: str = Field(min_length=1, max_length=64)
    symbol: Symbol
    side: OrderSide
    outcome: DecisionOutcome
    primary_reason_code: ReasonCode
    original_quantity: Decimal = Field(ge=Decimal("0"))
    executed_quantity: Decimal = Field(ge=Decimal("0"))
    protected_quantity: Decimal = Field(ge=Decimal("0"))
    reference_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    morning_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    estimated_delta: Decimal | None = None
    currency: Currency
    decided_at_utc: datetime
    valuation_status: Literal["valued", "pending_quote"]

    @field_validator("decided_at_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)


class SleepMorningDigest(BaseModel):
    """Morning comparison report summarizing overnight Sleep Mode actions."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    digest_id: str = Field(min_length=8, max_length=64)
    kst_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    window_start_utc: datetime
    window_end_utc: datetime
    blocked_buy_count: int = Field(ge=0)
    capped_buy_count: int = Field(ge=0)
    macro_blackout_block_count: int = Field(ge=0)
    protective_sell_count: int = Field(ge=0)
    valuation_status: Literal["valued", "partial", "pending_quote", "no_activity"]
    estimated_delta_usd: Decimal | None = None
    estimated_delta_krw: Decimal | None = None
    calendar_health: CalendarHealth
    rows: tuple[SleepDigestReceiptRow, ...] = ()
    generated_at_utc: datetime
    notified: bool = False

    @field_validator("window_start_utc", "window_end_utc", "generated_at_utc")
    @classmethod
    def _check_tz(cls, v: datetime) -> datetime:
        return _require_utc(v)


def is_in_sleep_window(config: SleepModeConfig, at_utc: datetime) -> tuple[bool, str]:
    """Return `(is_active, reason)` for `at_utc` using IANA DST-aware timezones (B.2).

    - `us_market_auto` delegates to `is_regular_market_open(Exchange.NASDAQ, at_utc)`,
      automatically tracking EDT (22:30-05:00 KST) vs EST (23:30-06:00 KST) and
      Saturday early-morning KST (= US Friday session).
    - `custom_kst` evaluates the half-open interval `[start_kst, end_kst)` in `Asia/Seoul`,
      supporting midnight-crossing windows such as `23:00` to `06:30`.
    """
    now = _require_utc(at_utc)

    if config.schedule_mode == "us_market_auto":
        if is_regular_market_open(Exchange.NASDAQ, now):
            return True, "us_regular_session_open"
        return False, "us_regular_session_closed"

    local_dt = now.astimezone(KST)
    local_t = local_dt.time()
    start_t = _parse_hhmm(config.start_kst)
    end_t = _parse_hhmm(config.end_kst)

    if start_t < end_t:
        active = start_t <= local_t < end_t
    else:
        active = local_t >= start_t or local_t < end_t

    label = f"{config.start_kst}-{config.end_kst}"
    if active:
        return True, f"custom_kst_window:{label}"
    return False, f"outside_custom_kst_window:{label}"


def find_active_macro_blackout(
    config: SleepModeConfig,
    events: Sequence[MacroEvent],
    at_utc: datetime,
) -> MacroEvent | None:
    """Return the active enabled MacroEvent covering `at_utc` (`[start, end)`), or None."""
    now = _require_utc(at_utc)
    if not config.enabled or not config.macro_blackout_enabled:
        return None

    ordered = sorted(events, key=lambda ev: (ev.scheduled_at_utc, ev.event_id))
    for ev in ordered:
        if not ev.enabled:
            continue
        if ev.blackout_start_utc <= now < ev.blackout_end_utc:
            return ev
    return None


def compute_sleep_runtime_status(
    config: SleepModeConfig,
    events: Sequence[MacroEvent],
    at_utc: datetime,
    *,
    upcoming_limit: int = 3,
) -> SleepModeRuntimeStatus:
    """Compute derived runtime Sleep Mode status for UI pills, drawers, and diagnostics."""
    now = _require_utc(at_utc)
    now_kst = now.astimezone(KST)
    now_ny = now.astimezone(NY_TZ)

    in_window, window_reason = is_in_sleep_window(config, now)
    active_event = find_active_macro_blackout(config, events, now)
    health = compute_calendar_health(events, now)

    builtins = [ev for ev in events if ev.source == "builtin"]
    coverage_end = max((ev.scheduled_at_utc for ev in builtins), default=None)

    upcoming = tuple(
        sorted(
            (ev for ev in events if ev.enabled and ev.blackout_end_utc > now),
            key=lambda ev: (ev.scheduled_at_utc, ev.event_id),
        )[:upcoming_limit]
    )

    effective_state: SleepEffectiveState
    if not config.enabled:
        effective_state = "off"
    elif active_event is not None:
        effective_state = "active_blackout"
    elif in_window:
        effective_state = "active_sleep"
    else:
        effective_state = "armed"

    return SleepModeRuntimeStatus(
        now_utc=now,
        now_kst_iso=now_kst.isoformat(),
        now_ny_iso=now_ny.isoformat(),
        is_sleep_window_active=in_window,
        window_reason=window_reason,
        active_blackout_event=active_event,
        effective_state=effective_state,
        calendar_health=health,
        calendar_version=MACRO_CALENDAR_VERSION,
        calendar_coverage_end_utc=coverage_end,
        next_macro_events=upcoming,
    )


def evaluate_sleep_guard(
    intent: OrderIntent,
    config: SleepModeConfig,
    events: Sequence[MacroEvent],
    at_utc: datetime,
) -> SleepGuardDecision:
    """Evaluate Sleep Mode and Macro Blackout policy deterministically for one OrderIntent.

    Invariants:
      - Rule 0 (Unbreakable Protective Exit Invariant): `OrderSide.SELL` ALWAYS returns
        `action="allow"` regardless of Sleep Mode state, macro blackout, or calendar staleness.
      - Macro blackout takes precedence over `cap_size`.
      - `cap_size` floors fractional quantities with `ROUND_DOWN`; if `capped_qty <= 0`,
        fails closed as `block` (`sleep_mode_capped_to_zero`), never rounding up.
    """
    now = _require_utc(at_utc)

    # Rule 0: Unbreakable Protective Exit Invariant
    if intent.side == OrderSide.SELL:
        return SleepGuardDecision(
            action="allow",
            effective_quantity=intent.quantity,
            original_quantity=intent.quantity,
            outcome=None,
            reason_code=None,
            reason_detail="protective_sell_always_allowed",
        )

    if not config.enabled:
        return SleepGuardDecision(
            action="allow",
            effective_quantity=intent.quantity,
            original_quantity=intent.quantity,
            outcome=None,
            reason_code=None,
            reason_detail="sleep_mode_disabled",
        )

    if config.target_markets == "us_only" and not intent.symbol.exchange.is_us:
        return SleepGuardDecision(
            action="allow",
            effective_quantity=intent.quantity,
            original_quantity=intent.quantity,
            outcome=None,
            reason_code=None,
            reason_detail="market_excluded_by_target_markets",
        )

    active_event = find_active_macro_blackout(config, events, now)
    if active_event is not None:
        return SleepGuardDecision(
            action="block",
            effective_quantity=Decimal("0"),
            original_quantity=intent.quantity,
            outcome=DecisionOutcome.MACRO_BLACKOUT_BLOCKED,
            reason_code=ReasonCode.MACRO_BLACKOUT_BLOCKED,
            reason_detail=f"macro_blackout:{active_event.kind}:{active_event.event_id}",
            multiplier_applied=Decimal("0"),
            active_event=active_event,
        )

    in_window, window_reason = is_in_sleep_window(config, now)
    if not in_window:
        return SleepGuardDecision(
            action="allow",
            effective_quantity=intent.quantity,
            original_quantity=intent.quantity,
            outcome=None,
            reason_code=None,
            reason_detail=window_reason,
            window_reason=window_reason,
        )

    if config.action_policy == "block_all" or config.buy_size_multiplier == Decimal("0"):
        return SleepGuardDecision(
            action="block",
            effective_quantity=Decimal("0"),
            original_quantity=intent.quantity,
            outcome=DecisionOutcome.SLEEP_MODE_BLOCKED,
            reason_code=ReasonCode.SLEEP_MODE_BLOCKED,
            reason_detail="sleep_mode_block_all",
            multiplier_applied=Decimal("0"),
            window_reason=window_reason,
        )

    if config.buy_size_multiplier == Decimal("1"):
        return SleepGuardDecision(
            action="allow",
            effective_quantity=intent.quantity,
            original_quantity=intent.quantity,
            outcome=None,
            reason_code=None,
            reason_detail="sleep_mode_multiplier_one",
            multiplier_applied=Decimal("1"),
            window_reason=window_reason,
        )

    capped_qty = (intent.quantity * config.buy_size_multiplier).quantize(
        Decimal("1"),
        rounding=ROUND_DOWN,
    )
    if capped_qty <= Decimal("0"):
        return SleepGuardDecision(
            action="block",
            effective_quantity=Decimal("0"),
            original_quantity=intent.quantity,
            outcome=DecisionOutcome.SLEEP_MODE_BLOCKED,
            reason_code=ReasonCode.SLEEP_MODE_BLOCKED,
            reason_detail="sleep_mode_capped_to_zero",
            multiplier_applied=config.buy_size_multiplier,
            window_reason=window_reason,
        )

    if capped_qty < intent.quantity:
        return SleepGuardDecision(
            action="cap",
            effective_quantity=capped_qty,
            original_quantity=intent.quantity,
            outcome=DecisionOutcome.SLEEP_MODE_CAPPED,
            reason_code=ReasonCode.SLEEP_MODE_CAPPED,
            reason_detail=f"sleep_mode_capped:{intent.quantity}->{capped_qty}",
            multiplier_applied=config.buy_size_multiplier,
            window_reason=window_reason,
        )

    return SleepGuardDecision(
        action="allow",
        effective_quantity=intent.quantity,
        original_quantity=intent.quantity,
        outcome=None,
        reason_code=None,
        reason_detail="sleep_mode_quantity_unchanged",
        multiplier_applied=config.buy_size_multiplier,
        window_reason=window_reason,
    )


async def ensure_sleep_mode_schema(store: StateStore) -> None:
    """Idempotently create Sleep Mode tables and seed default config + builtin macro calendar."""
    conn = store._require_conn()
    await conn.executescript(SLEEP_MODE_SCHEMA_SQL)

    default_cfg = SleepModeConfig()
    await conn.execute(
        """
        INSERT OR IGNORE INTO sleep_mode_config (
            id, enabled, schedule_mode, start_kst, end_kst,
            target_markets, action_policy, buy_size_multiplier,
            macro_blackout_enabled, digest_hour_kst, digest_minute_kst,
            updated_at_utc
        ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            1 if default_cfg.enabled else 0,
            default_cfg.schedule_mode,
            default_cfg.start_kst,
            default_cfg.end_kst,
            default_cfg.target_markets,
            default_cfg.action_policy,
            str(default_cfg.buy_size_multiplier),
            1 if default_cfg.macro_blackout_enabled else 0,
            default_cfg.digest_hour_kst,
            default_cfg.digest_minute_kst,
            default_cfg.updated_at_utc.isoformat(),
        ),
    )

    releases = get_builtin_macro_releases()
    await conn.executemany(
        """
        INSERT OR IGNORE INTO macro_events (
            event_id, kind, title, scheduled_at_utc,
            pre_minutes, post_minutes, enabled, source
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                r.event_id,
                r.kind,
                r.title,
                r.scheduled_at_utc.isoformat(),
                r.pre_minutes,
                r.post_minutes,
                1,
                r.source,
            )
            for r in releases
        ],
    )
    await conn.commit()


class SleepModeStore:
    """Dedicated persistence helper over StateStore for Sleep Mode tables."""

    def __init__(self, store: StateStore) -> None:
        self._store = store

    async def ensure_schema(self) -> None:
        await ensure_sleep_mode_schema(self._store)

    async def get_config(self) -> SleepModeConfig:
        await self.ensure_schema()
        conn = self._store._require_conn()
        async with conn.execute(
            "SELECT * FROM sleep_mode_config WHERE id = 1"
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return SleepModeConfig()
        return _row_to_config(row)

    async def save_config(self, config: SleepModeConfig) -> SleepModeConfig:
        await self.ensure_schema()
        conn = self._store._require_conn()
        await conn.execute(
            """
            INSERT INTO sleep_mode_config (
                id, enabled, schedule_mode, start_kst, end_kst,
                target_markets, action_policy, buy_size_multiplier,
                macro_blackout_enabled, digest_hour_kst, digest_minute_kst,
                updated_at_utc
            ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                enabled = excluded.enabled,
                schedule_mode = excluded.schedule_mode,
                start_kst = excluded.start_kst,
                end_kst = excluded.end_kst,
                target_markets = excluded.target_markets,
                action_policy = excluded.action_policy,
                buy_size_multiplier = excluded.buy_size_multiplier,
                macro_blackout_enabled = excluded.macro_blackout_enabled,
                digest_hour_kst = excluded.digest_hour_kst,
                digest_minute_kst = excluded.digest_minute_kst,
                updated_at_utc = excluded.updated_at_utc
            """,
            (
                1 if config.enabled else 0,
                config.schedule_mode,
                config.start_kst,
                config.end_kst,
                config.target_markets,
                config.action_policy,
                str(config.buy_size_multiplier),
                1 if config.macro_blackout_enabled else 0,
                config.digest_hour_kst,
                config.digest_minute_kst,
                config.updated_at_utc.isoformat(),
            ),
        )
        await conn.commit()
        return config

    async def list_events(self, *, include_disabled: bool = True) -> list[MacroEvent]:
        await self.ensure_schema()
        conn = self._store._require_conn()
        where_sql = "" if include_disabled else "WHERE enabled = 1"
        async with conn.execute(
            f"""
            SELECT * FROM macro_events
            {where_sql}
            ORDER BY scheduled_at_utc ASC, event_id ASC
            """
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_macro_event(r) for r in rows]

    async def get_event(self, event_id: str) -> MacroEvent | None:
        await self.ensure_schema()
        conn = self._store._require_conn()
        async with conn.execute(
            "SELECT * FROM macro_events WHERE event_id = ?",
            (event_id,),
        ) as cur:
            row = await cur.fetchone()
        return _row_to_macro_event(row) if row is not None else None

    async def upsert_event(self, event: MacroEvent) -> MacroEvent:
        await self.ensure_schema()
        conn = self._store._require_conn()
        await conn.execute(
            """
            INSERT INTO macro_events (
                event_id, kind, title, scheduled_at_utc,
                pre_minutes, post_minutes, enabled, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(event_id) DO UPDATE SET
                kind = excluded.kind,
                title = excluded.title,
                scheduled_at_utc = excluded.scheduled_at_utc,
                pre_minutes = excluded.pre_minutes,
                post_minutes = excluded.post_minutes,
                enabled = excluded.enabled,
                source = excluded.source
            """,
            (
                event.event_id,
                event.kind,
                event.title,
                event.scheduled_at_utc.isoformat(),
                event.pre_minutes,
                event.post_minutes,
                1 if event.enabled else 0,
                event.source,
            ),
        )
        await conn.commit()
        return event

    async def set_event_enabled(self, event_id: str, enabled: bool) -> MacroEvent:
        existing = await self.get_event(event_id)
        if existing is None:
            raise KeyError(f"Macro event not found: {event_id!r}")
        updated = existing.model_copy(update={"enabled": enabled})
        return await self.upsert_event(updated)

    async def delete_event(self, event_id: str) -> None:
        existing = await self.get_event(event_id)
        if existing is None:
            raise KeyError(f"Macro event not found: {event_id!r}")
        if existing.source == "builtin":
            raise ValueError(
                f"Builtin macro event {event_id!r} cannot be deleted; disable it instead."
            )
        conn = self._store._require_conn()
        await conn.execute("DELETE FROM macro_events WHERE event_id = ?", (event_id,))
        await conn.commit()

    async def get_digest(self, kst_date: str) -> SleepMorningDigest | None:
        await self.ensure_schema()
        conn = self._store._require_conn()
        async with conn.execute(
            "SELECT payload_json, notified FROM sleep_digests WHERE kst_date = ?",
            (kst_date,),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        digest = SleepMorningDigest.model_validate_json(str(row["payload_json"]))
        return digest.model_copy(update={"notified": bool(row["notified"])})

    async def get_latest_digest(self) -> SleepMorningDigest | None:
        await self.ensure_schema()
        conn = self._store._require_conn()
        async with conn.execute(
            "SELECT payload_json, notified FROM sleep_digests ORDER BY kst_date DESC LIMIT 1"
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        digest = SleepMorningDigest.model_validate_json(str(row["payload_json"]))
        return digest.model_copy(update={"notified": bool(row["notified"])})

    async def has_calendar_warned(self, kst_date: str) -> bool:
        await self.ensure_schema()
        conn = self._store._require_conn()
        async with conn.execute(
            "SELECT calendar_warned FROM sleep_digests WHERE kst_date = ?",
            (kst_date,),
        ) as cur:
            row = await cur.fetchone()
        return bool(row["calendar_warned"]) if row is not None else False

    async def save_digest(
        self,
        digest: SleepMorningDigest,
        *,
        overwrite: bool = False,
        calendar_warned: bool = False,
    ) -> SleepMorningDigest:
        await self.ensure_schema()
        conn = self._store._require_conn()
        payload = digest.model_dump_json()
        if overwrite:
            await conn.execute(
                """
                INSERT INTO sleep_digests (
                    kst_date, digest_id, payload_json, notified, calendar_warned, generated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(kst_date) DO UPDATE SET
                    digest_id = excluded.digest_id,
                    payload_json = excluded.payload_json,
                    notified = CASE WHEN sleep_digests.notified = 1 THEN 1 ELSE excluded.notified END,
                    calendar_warned = CASE
                        WHEN sleep_digests.calendar_warned = 1 THEN 1
                        ELSE excluded.calendar_warned
                    END,
                    generated_at_utc = excluded.generated_at_utc
                """,
                (
                    digest.kst_date,
                    digest.digest_id,
                    payload,
                    1 if digest.notified else 0,
                    1 if calendar_warned else 0,
                    digest.generated_at_utc.isoformat(),
                ),
            )
        else:
            await conn.execute(
                """
                INSERT OR IGNORE INTO sleep_digests (
                    kst_date, digest_id, payload_json, notified, calendar_warned, generated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    digest.kst_date,
                    digest.digest_id,
                    payload,
                    1 if digest.notified else 0,
                    1 if calendar_warned else 0,
                    digest.generated_at_utc.isoformat(),
                ),
            )
        await conn.commit()
        persisted = await self.get_digest(digest.kst_date)
        return persisted if persisted is not None else digest

    async def mark_digest_notified(self, kst_date: str) -> None:
        await self.ensure_schema()
        conn = self._store._require_conn()
        await conn.execute(
            "UPDATE sleep_digests SET notified = 1 WHERE kst_date = ?",
            (kst_date,),
        )
        await conn.commit()

    async def mark_calendar_warned(self, kst_date: str) -> None:
        await self.ensure_schema()
        conn = self._store._require_conn()
        await conn.execute(
            "UPDATE sleep_digests SET calendar_warned = 1 WHERE kst_date = ?",
            (kst_date,),
        )
        await conn.commit()


def _row_to_config(row: aiosqlite.Row) -> SleepModeConfig:
    return SleepModeConfig(
        enabled=bool(row["enabled"]),
        schedule_mode=cast(SleepScheduleMode, str(row["schedule_mode"])),
        start_kst=str(row["start_kst"]),
        end_kst=str(row["end_kst"]),
        target_markets=cast(SleepTargetMarkets, str(row["target_markets"])),
        action_policy=cast(SleepActionPolicy, str(row["action_policy"])),
        buy_size_multiplier=Decimal(str(row["buy_size_multiplier"])),
        macro_blackout_enabled=bool(row["macro_blackout_enabled"]),
        digest_hour_kst=int(row["digest_hour_kst"]),
        digest_minute_kst=int(row["digest_minute_kst"]),
        updated_at_utc=datetime.fromisoformat(str(row["updated_at_utc"])),
    )


def _row_to_macro_event(row: aiosqlite.Row) -> MacroEvent:
    return MacroEvent(
        event_id=str(row["event_id"]),
        kind=cast(MacroEventKind, str(row["kind"])),
        title=str(row["title"]),
        scheduled_at_utc=datetime.fromisoformat(str(row["scheduled_at_utc"])),
        pre_minutes=int(row["pre_minutes"]),
        post_minutes=int(row["post_minutes"]),
        enabled=bool(row["enabled"]),
        source=cast(MacroEventSource, str(row["source"])),
    )
