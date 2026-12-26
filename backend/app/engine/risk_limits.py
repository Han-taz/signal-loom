"""Dynamic RiskLimitsService with non-overridable hard ceilings and audit trail (B.2, G.5, G.6)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from app.db.store import StateStore
from app.domain.models import RiskConfig, TradingMode
from app.engine.risk import RiskManager
from app.engine.xray_models import (
    RiskLimitHardBounds,
    RiskLimitResetRequest,
    RiskLimitsAuditEntry,
    RiskLimitsResponse,
    RiskLimitsUpdateRequest,
)
from app.notifications.base import AlertEvent, AlertSeverity, CompositeNotifier, Notifier
from app.notifications.wording import MODE_WORD

DEFAULT_USDKRW_RATE = Decimal("1380")
MIN_LOOSENING_REASON_LEN = 4

RISK_LIMITS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS risk_limits_overrides (
    mode TEXT PRIMARY KEY,
    max_order_notional_krw TEXT NOT NULL,
    max_order_notional_usd TEXT NOT NULL,
    max_symbol_weight TEXT NOT NULL,
    max_daily_loss_pct TEXT NOT NULL,
    max_drawdown_pct TEXT NOT NULL,
    enforce_market_hours INTEGER NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS risk_limits_audit (
    audit_id TEXT PRIMARY KEY,
    mode TEXT NOT NULL,
    action TEXT NOT NULL,
    loosened INTEGER NOT NULL,
    reason TEXT NOT NULL,
    changed_fields_json TEXT NOT NULL,
    before_json TEXT NOT NULL,
    after_json TEXT NOT NULL,
    changed_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_risk_limits_audit_mode_time
    ON risk_limits_audit (mode, changed_at_utc DESC);

CREATE TABLE IF NOT EXISTS fx_rates (
    pair TEXT PRIMARY KEY,
    rate TEXT NOT NULL,
    source TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);
"""


class RiskLimitValidationError(ValueError):
    """Raised when a dynamic risk-limit update violates hard safety ceilings or audit rules."""

    def __init__(self, reasons: tuple[str, ...]) -> None:
        self.reasons = reasons
        super().__init__("; ".join(reasons))


def get_hard_bounds(mode: TradingMode) -> RiskLimitHardBounds:
    """Return non-overridable hard safety ceilings for a given TradingMode."""
    if mode == TradingMode.LIVE:
        return RiskLimitHardBounds(
            mode=TradingMode.LIVE,
            max_order_notional_krw_ceiling=Decimal("10000000"),
            max_order_notional_usd_ceiling=Decimal("10000"),
            max_symbol_weight_ceiling=Decimal("0.50"),
            max_daily_loss_pct_ceiling=Decimal("0.10"),
            max_drawdown_pct_ceiling=Decimal("0.25"),
            market_hours_locked_true=True,
        )
    return RiskLimitHardBounds(
        mode=mode,
        max_order_notional_krw_ceiling=Decimal("50000000"),
        max_order_notional_usd_ceiling=Decimal("50000"),
        max_symbol_weight_ceiling=Decimal("1.00"),
        max_daily_loss_pct_ceiling=Decimal("0.20"),
        max_drawdown_pct_ceiling=Decimal("0.50"),
        market_hours_locked_true=False,
    )


async def ensure_risk_limits_schema(store: StateStore) -> None:
    """Idempotently create risk_limits_overrides, risk_limits_audit, and fx_rates tables."""
    conn = store._require_conn()
    await conn.executescript(RISK_LIMITS_SCHEMA_SQL)
    await conn.commit()


async def get_cached_usdkrw(
    store: StateStore,
    *,
    default_rate: Decimal = DEFAULT_USDKRW_RATE,
) -> tuple[Decimal, Literal["cached", "default_fallback"]]:
    """Read cached USD/KRW FX rate from SQLite or fall back safely to default_rate."""
    await ensure_risk_limits_schema(store)
    conn = store._require_conn()
    async with conn.execute(
        "SELECT rate FROM fx_rates WHERE pair = ?",
        ("USD/KRW",),
    ) as cur:
        row = await cur.fetchone()
    if row is None:
        return default_rate, "default_fallback"
    parsed = Decimal(str(row["rate"]))
    if parsed <= Decimal("0"):
        return default_rate, "default_fallback"
    return parsed, "cached"


async def upsert_fx_rate(
    store: StateStore,
    *,
    pair: str,
    rate: Decimal,
    source: str,
    now_utc: datetime | None = None,
) -> None:
    """Persist an exact-Decimal FX rate into fx_rates."""
    if rate <= Decimal("0"):
        raise ValueError(f"FX rate must be strictly positive, got {rate}.")
    await ensure_risk_limits_schema(store)
    conn = store._require_conn()
    ts = (now_utc or datetime.now(UTC)).astimezone(UTC).isoformat()
    await conn.execute(
        """
        INSERT INTO fx_rates (pair, rate, source, updated_at_utc)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(pair) DO UPDATE SET
            rate = excluded.rate,
            source = excluded.source,
            updated_at_utc = excluded.updated_at_utc
        """,
        (pair.strip().upper(), str(rate), source.strip() or "manual", ts),
    )
    await conn.commit()


def validate_against_hard_bounds(config: RiskConfig, bounds: RiskLimitHardBounds) -> tuple[str, ...]:
    """Return tuple of violation codes if config exceeds non-overridable ceilings."""
    violations: list[str] = []
    if config.max_order_notional_krw > bounds.max_order_notional_krw_ceiling:
        violations.append(
            f"max_order_notional_krw_exceeds_ceiling:{config.max_order_notional_krw}>{bounds.max_order_notional_krw_ceiling}"
        )
    if config.max_order_notional_usd > bounds.max_order_notional_usd_ceiling:
        violations.append(
            f"max_order_notional_usd_exceeds_ceiling:{config.max_order_notional_usd}>{bounds.max_order_notional_usd_ceiling}"
        )
    if config.max_symbol_weight > bounds.max_symbol_weight_ceiling:
        violations.append(
            f"max_symbol_weight_exceeds_ceiling:{config.max_symbol_weight}>{bounds.max_symbol_weight_ceiling}"
        )
    if config.max_daily_loss_pct > bounds.max_daily_loss_pct_ceiling:
        violations.append(
            f"max_daily_loss_pct_exceeds_ceiling:{config.max_daily_loss_pct}>{bounds.max_daily_loss_pct_ceiling}"
        )
    if config.max_drawdown_pct > bounds.max_drawdown_pct_ceiling:
        violations.append(
            f"max_drawdown_pct_exceeds_ceiling:{config.max_drawdown_pct}>{bounds.max_drawdown_pct_ceiling}"
        )
    if bounds.market_hours_locked_true and not config.enforce_market_hours:
        violations.append("enforce_market_hours_locked_true_in_live_mode")
    return tuple(violations)


def detect_changes_and_loosening(
    before: RiskConfig,
    after: RiskConfig,
) -> tuple[tuple[str, ...], bool]:
    """Return (changed_field_names, is_loosening) comparing before -> after RiskConfig."""
    changed: list[str] = []
    loosened = False

    numeric_fields = (
        "max_order_notional_krw",
        "max_order_notional_usd",
        "max_symbol_weight",
        "max_daily_loss_pct",
        "max_drawdown_pct",
    )
    for field in numeric_fields:
        prev_val: Decimal = getattr(before, field)
        next_val: Decimal = getattr(after, field)
        if prev_val != next_val:
            changed.append(field)
            if next_val > prev_val:
                loosened = True

    if before.enforce_market_hours != after.enforce_market_hours:
        changed.append("enforce_market_hours")
        if before.enforce_market_hours and not after.enforce_market_hours:
            loosened = True

    return tuple(changed), loosened


class RiskLimitsService:
    """Manages persisted per-mode dynamic risk limits, hard bounds, and append-only audits."""

    def __init__(
        self,
        *,
        store: StateStore,
        risk_manager: RiskManager,
        mode: TradingMode,
        defaults: RiskConfig | None = None,
        notifier: Notifier | None = None,
    ) -> None:
        self._store = store
        self._risk_manager = risk_manager
        self._mode = mode
        self._defaults = defaults or risk_manager.config
        self._notifier: Notifier = notifier or CompositeNotifier()
        self._bounds = get_hard_bounds(mode)

    @property
    def mode(self) -> TradingMode:
        return self._mode

    @property
    def defaults(self) -> RiskConfig:
        return self._defaults

    @property
    def hard_bounds(self) -> RiskLimitHardBounds:
        return self._bounds

    async def load_and_apply(self) -> RiskConfig:
        """Startup hook: ensure schema, load persisted override for active mode, and apply."""
        await ensure_risk_limits_schema(self._store)
        conn = self._store._require_conn()
        async with conn.execute(
            """
            SELECT max_order_notional_krw, max_order_notional_usd, max_symbol_weight,
                   max_daily_loss_pct, max_drawdown_pct, enforce_market_hours
            FROM risk_limits_overrides
            WHERE mode = ?
            """,
            (self._mode.value,),
        ) as cur:
            row = await cur.fetchone()

        if row is None:
            # Always validate startup defaults against hard bounds too (P0-11)
            default_violations = validate_against_hard_bounds(self._defaults, self._bounds)
            if default_violations:
                raise RiskLimitValidationError(default_violations)
            return self._risk_manager.config

        candidate = RiskConfig(
            max_order_notional_krw=Decimal(str(row["max_order_notional_krw"])),
            max_order_notional_usd=Decimal(str(row["max_order_notional_usd"])),
            max_symbol_weight=Decimal(str(row["max_symbol_weight"])),
            max_daily_loss_pct=Decimal(str(row["max_daily_loss_pct"])),
            max_drawdown_pct=Decimal(str(row["max_drawdown_pct"])),
            enforce_market_hours=bool(row["enforce_market_hours"]),
            allowed_symbols=self._defaults.allowed_symbols,
            blocked_symbols=self._defaults.blocked_symbols,
        )
        violations = validate_against_hard_bounds(candidate, self._bounds)
        if violations:
            raise RiskLimitValidationError(violations)

        self._risk_manager.update_config(candidate)
        return candidate

    async def update_limits(
        self,
        req: RiskLimitsUpdateRequest,
        *,
        now_utc: datetime | None = None,
    ) -> RiskLimitsResponse:
        """Validate, persist, audit, and atomically apply updated risk limits."""
        await ensure_risk_limits_schema(self._store)
        ts = (now_utc or datetime.now(UTC)).astimezone(UTC)
        before = self._risk_manager.config

        updates: dict[str, object] = {}
        if req.max_order_notional_krw is not None:
            updates["max_order_notional_krw"] = req.max_order_notional_krw
        if req.max_order_notional_usd is not None:
            updates["max_order_notional_usd"] = req.max_order_notional_usd
        if req.max_symbol_weight is not None:
            updates["max_symbol_weight"] = req.max_symbol_weight
        if req.max_daily_loss_pct is not None:
            updates["max_daily_loss_pct"] = req.max_daily_loss_pct
        if req.max_drawdown_pct is not None:
            updates["max_drawdown_pct"] = req.max_drawdown_pct
        if req.enforce_market_hours is not None:
            updates["enforce_market_hours"] = req.enforce_market_hours

        candidate = before.model_copy(update=updates)
        violations = validate_against_hard_bounds(candidate, self._bounds)
        if violations:
            raise RiskLimitValidationError(violations)

        changed_fields, loosened = detect_changes_and_loosening(before, candidate)
        cleaned_reason = req.reason.strip()
        if loosened and len(cleaned_reason) < MIN_LOOSENING_REASON_LEN:
            raise RiskLimitValidationError(
                (
                    f"loosening_requires_reason:reason must be at least {MIN_LOOSENING_REASON_LEN} characters",
                )
            )

        ts_iso = ts.isoformat()
        async with self._store.transaction() as conn:
            await conn.execute(
                """
                INSERT INTO risk_limits_overrides (
                    mode, max_order_notional_krw, max_order_notional_usd,
                    max_symbol_weight, max_daily_loss_pct, max_drawdown_pct,
                    enforce_market_hours, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(mode) DO UPDATE SET
                    max_order_notional_krw = excluded.max_order_notional_krw,
                    max_order_notional_usd = excluded.max_order_notional_usd,
                    max_symbol_weight = excluded.max_symbol_weight,
                    max_daily_loss_pct = excluded.max_daily_loss_pct,
                    max_drawdown_pct = excluded.max_drawdown_pct,
                    enforce_market_hours = excluded.enforce_market_hours,
                    updated_at_utc = excluded.updated_at_utc
                """,
                (
                    self._mode.value,
                    str(candidate.max_order_notional_krw),
                    str(candidate.max_order_notional_usd),
                    str(candidate.max_symbol_weight),
                    str(candidate.max_daily_loss_pct),
                    str(candidate.max_drawdown_pct),
                    1 if candidate.enforce_market_hours else 0,
                    ts_iso,
                ),
            )
            await self._append_audit_row(
                action="update",
                loosened=loosened,
                reason=cleaned_reason or "tightened-risk-limits",
                changed_fields=changed_fields,
                before=before,
                after=candidate,
                changed_at_utc=ts,
            )

        self._risk_manager.update_config(candidate)

        if loosened:
            await self._notifier.send(
                AlertEvent(
                    kind="risk_limits_loosened",
                    severity=AlertSeverity.WARNING,
                    title=f"{MODE_WORD[self._mode]} 위험 한도를 넓힘",
                    message=f"적은 이유: {cleaned_reason}",
                    details={
                        "mode": self._mode.value,
                        "changed_fields": ",".join(changed_fields),
                        "max_order_notional_krw": str(candidate.max_order_notional_krw),
                        "max_order_notional_usd": str(candidate.max_order_notional_usd),
                        "max_symbol_weight": str(candidate.max_symbol_weight),
                        "max_daily_loss_pct": str(candidate.max_daily_loss_pct),
                        "max_drawdown_pct": str(candidate.max_drawdown_pct),
                        "enforce_market_hours": str(candidate.enforce_market_hours),
                    },
                    occurred_at_utc=ts,
                )
            )

        return await self.get_limits_response()

    async def reset_defaults(
        self,
        req: RiskLimitResetRequest | None = None,
        *,
        now_utc: datetime | None = None,
    ) -> RiskLimitsResponse:
        """Delete mode override and restore defaults with audit trail."""
        await ensure_risk_limits_schema(self._store)
        ts = (now_utc or datetime.now(UTC)).astimezone(UTC)
        before = self._risk_manager.config
        after = self._defaults
        default_violations = validate_against_hard_bounds(after, self._bounds)
        if default_violations:
            raise RiskLimitValidationError(default_violations)

        changed_fields, loosened = detect_changes_and_loosening(before, after)
        cleaned_reason = (req.reason if req is not None else "reset-to-defaults").strip()
        if loosened and len(cleaned_reason) < MIN_LOOSENING_REASON_LEN:
            raise RiskLimitValidationError(
                (
                    f"loosening_requires_reason:reason must be at least {MIN_LOOSENING_REASON_LEN} characters",
                )
            )

        async with self._store.transaction() as conn:
            await conn.execute(
                "DELETE FROM risk_limits_overrides WHERE mode = ?",
                (self._mode.value,),
            )
            await self._append_audit_row(
                action="reset",
                loosened=loosened,
                reason=cleaned_reason or "reset-to-defaults",
                changed_fields=changed_fields,
                before=before,
                after=after,
                changed_at_utc=ts,
            )

        self._risk_manager.update_config(after)

        if loosened:
            await self._notifier.send(
                AlertEvent(
                    kind="risk_limits_loosened",
                    severity=AlertSeverity.WARNING,
                    title=f"{MODE_WORD[self._mode]} 위험 한도를 더 넓은 기본값으로 되돌림",
                    message=f"적은 이유: {cleaned_reason}",
                    details={
                        "mode": self._mode.value,
                        "changed_fields": ",".join(changed_fields),
                    },
                    occurred_at_utc=ts,
                )
            )

        return await self.get_limits_response()

    async def get_limits_response(self, *, audit_limit: int = 20) -> RiskLimitsResponse:
        """Return active limits, defaults, hard bounds, and mode-scoped audit trail."""
        await ensure_risk_limits_schema(self._store)
        conn = self._store._require_conn()

        async with conn.execute(
            "SELECT updated_at_utc FROM risk_limits_overrides WHERE mode = ?",
            (self._mode.value,),
        ) as cur:
            override_row = await cur.fetchone()

        has_override = override_row is not None
        updated_at_utc = (
            datetime.fromisoformat(str(override_row["updated_at_utc"])).astimezone(UTC)
            if override_row is not None
            else None
        )

        async with conn.execute(
            """
            SELECT audit_id, mode, action, loosened, reason,
                   changed_fields_json, before_json, after_json, changed_at_utc
            FROM risk_limits_audit
            WHERE mode = ?
            ORDER BY changed_at_utc DESC, rowid DESC
            LIMIT ?
            """,
            (self._mode.value, audit_limit),
        ) as cur:
            rows = await cur.fetchall()

        history: list[RiskLimitsAuditEntry] = []
        for row in rows:
            action_raw = str(row["action"])
            action: Literal["update", "reset"] = "reset" if action_raw == "reset" else "update"
            raw_fields = json.loads(str(row["changed_fields_json"]))
            changed_fields = tuple(str(item) for item in raw_fields) if isinstance(raw_fields, list) else ()
            history.append(
                RiskLimitsAuditEntry(
                    audit_id=str(row["audit_id"]),
                    mode=TradingMode(str(row["mode"])),
                    changed_at_utc=datetime.fromisoformat(str(row["changed_at_utc"])).astimezone(UTC),
                    action=action,
                    loosened=bool(row["loosened"]),
                    reason=str(row["reason"]),
                    before_config=RiskConfig.model_validate_json(str(row["before_json"])),
                    after_config=RiskConfig.model_validate_json(str(row["after_json"])),
                    changed_fields=changed_fields,
                )
            )

        return RiskLimitsResponse(
            mode=self._mode,
            active=self._risk_manager.config,
            defaults=self._defaults,
            hard_bounds=self._bounds,
            has_override=has_override,
            updated_at_utc=updated_at_utc,
            audit_history=tuple(history),
        )

    async def _append_audit_row(
        self,
        *,
        action: Literal["update", "reset"],
        loosened: bool,
        reason: str,
        changed_fields: tuple[str, ...],
        before: RiskConfig,
        after: RiskConfig,
        changed_at_utc: datetime,
    ) -> None:
        conn = self._store._require_conn()
        audit_id = f"rla_{uuid.uuid4().hex[:16]}"
        await conn.execute(
            """
            INSERT INTO risk_limits_audit (
                audit_id, mode, action, loosened, reason,
                changed_fields_json, before_json, after_json, changed_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                audit_id,
                self._mode.value,
                action,
                1 if loosened else 0,
                reason,
                json.dumps(list(changed_fields)),
                before.model_dump_json(),
                after.model_dump_json(),
                changed_at_utc.astimezone(UTC).isoformat(),
            ),
        )
