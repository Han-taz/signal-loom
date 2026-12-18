"""Morning comparison digest service for Sleep Mode overnight activity (B.2, G.6)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from app.brokers.base import BrokerAdapter
from app.db.store import StateStore
from app.domain.models import Currency, OrderSide, OrderStatus, Quote, Symbol
from app.domain.receipts import DecisionOutcome, DecisionReceipt
from app.engine.macro_calendar import (
    KST,
    MACRO_CALENDAR_VERSION,
    compute_calendar_health,
)
from app.engine.sleep_mode import (
    SleepDigestReceiptRow,
    SleepModeConfig,
    SleepModeStore,
    SleepMorningDigest,
)
from app.notifications.base import AlertEvent, AlertSeverity, Notifier

logger = logging.getLogger(__name__)

_SLEEP_RECEIPT_OUTCOMES: tuple[DecisionOutcome, ...] = (
    DecisionOutcome.SLEEP_MODE_CAPPED,
    DecisionOutcome.SLEEP_MODE_BLOCKED,
    DecisionOutcome.MACRO_BLACKOUT_BLOCKED,
)


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("now_utc must be timezone-aware.")
    return value.astimezone(UTC)


def _parse_hhmm(value: str) -> time:
    hh_str, mm_str = value.split(":", 1)
    return time(int(hh_str), int(mm_str))


def _safe_decimal(raw: str | None, fallback: Decimal) -> Decimal:
    if raw is None:
        return fallback
    try:
        parsed = Decimal(raw)
    except InvalidOperation:
        return fallback
    return parsed if parsed >= Decimal("0") else fallback


def _compute_overnight_window(
    config: SleepModeConfig,
    now_utc: datetime,
) -> tuple[datetime, datetime, str]:
    """Return `(window_start_utc, window_end_utc, kst_date)` for the overnight review window."""
    now = _require_utc(now_utc)
    now_kst = now.astimezone(KST)
    kst_date = now_kst.date().isoformat()

    default_start_t = time(20, 0)
    if config.schedule_mode == "custom_kst":
        start_t = _parse_hhmm(config.start_kst)
        end_t = _parse_hhmm(config.end_kst)
        if start_t > end_t:
            effective_start_t = min(start_t, default_start_t)
            start_kst = datetime.combine(
                now_kst.date() - timedelta(days=1),
                effective_start_t,
                tzinfo=KST,
            )
        elif now_kst.time() >= start_t:
            start_kst = datetime.combine(now_kst.date(), start_t, tzinfo=KST)
        else:
            start_kst = datetime.combine(
                now_kst.date() - timedelta(days=1),
                default_start_t,
                tzinfo=KST,
            )
    else:
        start_kst = datetime.combine(
            now_kst.date() - timedelta(days=1),
            default_start_t,
            tzinfo=KST,
        )

    window_start_utc = start_kst.astimezone(UTC)
    if window_start_utc > now:
        window_start_utc = now - timedelta(hours=12)
    return window_start_utc, now, kst_date


class SleepMorningDigestService:
    """Aggregates overnight Sleep Mode receipts and protective exits into a morning digest."""

    def __init__(
        self,
        *,
        store: StateStore,
        broker: BrokerAdapter | None = None,
        notifier: Notifier | None = None,
        sleep_store: SleepModeStore | None = None,
    ) -> None:
        self._store = store
        self._broker = broker
        self._notifier = notifier
        self._sleep_store = sleep_store or SleepModeStore(store)

    async def maybe_run_morning_digest(self, now_utc: datetime) -> SleepMorningDigest | None:
        """Run the morning digest once per KST date after the configured KST digest time."""
        now = _require_utc(now_utc)
        await self._sleep_store.ensure_schema()

        config = await self._sleep_store.get_config()
        if not config.enabled:
            return None

        now_kst = now.astimezone(KST)
        scheduled_t = time(config.digest_hour_kst, config.digest_minute_kst)
        if now_kst.time() < scheduled_t:
            return None

        kst_date = now_kst.date().isoformat()
        existing = await self._sleep_store.get_digest(kst_date)
        if existing is not None:
            return None

        return await self.generate_digest(now, force=False)

    async def generate_digest(
        self,
        now_utc: datetime,
        *,
        force: bool = False,
    ) -> SleepMorningDigest:
        """Build, persist (idempotently by `kst_date`), and notify the morning comparison digest."""
        now = _require_utc(now_utc)
        await self._sleep_store.ensure_schema()

        config = await self._sleep_store.get_config()
        window_start_utc, window_end_utc, kst_date = _compute_overnight_window(config, now)

        existing = await self._sleep_store.get_digest(kst_date)
        if existing is not None and not force:
            return existing

        already_notified = existing.notified if existing is not None else False
        already_calendar_warned = await self._sleep_store.has_calendar_warned(kst_date)

        events = await self._sleep_store.list_events(include_disabled=True)
        calendar_health = compute_calendar_health(events, now)

        receipts = await self._store.list_receipts(
            outcomes=_SLEEP_RECEIPT_OUTCOMES,
            since_utc=window_start_utc,
            limit=500,
        )
        overnight_receipts = [
            r
            for r in receipts
            if window_start_utc <= r.decided_at_utc <= window_end_utc and r.symbol is not None
        ]

        orders = await self._store.list_orders(limit=500)
        protective_sell_count = sum(
            1
            for order in orders
            if order.side == OrderSide.SELL
            and order.status != OrderStatus.REJECTED
            and window_start_utc <= order.created_at_utc <= window_end_utc
        )

        quote_cache: dict[str, Quote | None] = {}
        rows: list[SleepDigestReceiptRow] = []
        blocked_buy_count = 0
        capped_buy_count = 0
        macro_blackout_block_count = 0

        for receipt in overnight_receipts:
            row = await self._build_receipt_row(receipt, quote_cache)
            if row is None:
                continue
            rows.append(row)
            if receipt.outcome == DecisionOutcome.SLEEP_MODE_BLOCKED:
                blocked_buy_count += 1
            elif receipt.outcome == DecisionOutcome.MACRO_BLACKOUT_BLOCKED:
                macro_blackout_block_count += 1
            elif receipt.outcome == DecisionOutcome.SLEEP_MODE_CAPPED:
                capped_buy_count += 1

        valued_rows = [r for r in rows if r.valuation_status == "valued" and r.estimated_delta is not None]
        if not rows:
            valuation_status = "no_activity"
        elif len(valued_rows) == len(rows):
            valuation_status = "valued"
        elif not valued_rows:
            valuation_status = "pending_quote"
        else:
            valuation_status = "partial"

        usd_deltas = [
            r.estimated_delta
            for r in valued_rows
            if r.currency == Currency.USD and r.estimated_delta is not None
        ]
        krw_deltas = [
            r.estimated_delta
            for r in valued_rows
            if r.currency == Currency.KRW and r.estimated_delta is not None
        ]
        estimated_delta_usd = (
            sum(usd_deltas, start=Decimal("0")) if usd_deltas else None
        )
        estimated_delta_krw = (
            sum(krw_deltas, start=Decimal("0")) if krw_deltas else None
        )

        digest = SleepMorningDigest(
            digest_id=f"sleep-digest-{kst_date}",
            kst_date=kst_date,
            window_start_utc=window_start_utc,
            window_end_utc=window_end_utc,
            blocked_buy_count=blocked_buy_count,
            capped_buy_count=capped_buy_count,
            macro_blackout_block_count=macro_blackout_block_count,
            protective_sell_count=protective_sell_count,
            valuation_status=valuation_status,
            estimated_delta_usd=estimated_delta_usd,
            estimated_delta_krw=estimated_delta_krw,
            calendar_health=calendar_health,
            rows=tuple(rows),
            generated_at_utc=now,
            notified=already_notified,
        )

        persisted = await self._sleep_store.save_digest(
            digest,
            overwrite=force,
            calendar_warned=already_calendar_warned,
        )

        if (
            self._notifier is not None
            and calendar_health == "stale_or_empty"
            and not already_calendar_warned
        ):
            await self._notifier.send(
                AlertEvent(
                    kind="macro_calendar_stale",
                    severity=AlertSeverity.WARNING,
                    title="Macro event calendar is stale or empty",
                    message=(
                        "No upcoming builtin FOMC/CPI/NFP events remain in the offline calendar. "
                        "Sleep Mode time windows and protective SELL exits continue normally, "
                        "but automatic macro blackouts require a calendar update or custom events."
                    ),
                    details={
                        "kst_date": kst_date,
                        "calendar_version": MACRO_CALENDAR_VERSION,
                        "calendar_health": calendar_health,
                    },
                    occurred_at_utc=now,
                )
            )
            await self._sleep_store.mark_calendar_warned(kst_date)

        if self._notifier is not None and not persisted.notified:
            await self._notifier.send(self._build_digest_alert(persisted))
            await self._sleep_store.mark_digest_notified(kst_date)
            persisted = persisted.model_copy(update={"notified": True})

        return persisted

    async def _lookup_quote(
        self,
        symbol: Symbol,
        cache: dict[str, Quote | None],
    ) -> Quote | None:
        key = symbol.canonical
        if key in cache:
            return cache[key]
        if self._broker is None:
            cache[key] = None
            return None
        try:
            quote = await self._broker.get_quote(symbol)
        except Exception:
            logger.warning("Morning digest quote lookup failed for %s; degrading to pending_quote", key)
            quote = None
        cache[key] = quote
        return quote

    async def _build_receipt_row(
        self,
        receipt: DecisionReceipt,
        quote_cache: dict[str, Quote | None],
    ) -> SleepDigestReceiptRow | None:
        if receipt.symbol is None:
            return None

        fallback_qty = receipt.quantity if receipt.quantity is not None else Decimal("0")
        original_qty = _safe_decimal(receipt.reason_params.get("original_quantity"), fallback_qty)

        if receipt.outcome == DecisionOutcome.SLEEP_MODE_CAPPED:
            executed_raw = (
                receipt.reason_params.get("capped_quantity")
                or receipt.reason_params.get("effective_quantity")
            )
            executed_qty = _safe_decimal(executed_raw, fallback_qty)
            if original_qty < executed_qty:
                original_qty = executed_qty
        else:
            executed_qty = Decimal("0")

        protected_qty = max(Decimal("0"), original_qty - executed_qty)
        ref_price = receipt.reference_price

        morning_price: Decimal | None = None
        estimated_delta: Decimal | None = None
        row_valuation: str = "pending_quote"

        if ref_price is not None and protected_qty > Decimal("0"):
            quote = await self._lookup_quote(receipt.symbol, quote_cache)
            if quote is not None:
                morning_price = quote.last_price
                # Positive delta => morning price fell below overnight reference (loss avoided).
                # Negative delta => morning price rose above overnight reference (upside missed).
                estimated_delta = (ref_price - morning_price) * protected_qty
                row_valuation = "valued"

        return SleepDigestReceiptRow(
            receipt_id=receipt.receipt_id,
            symbol=receipt.symbol,
            side=receipt.side or OrderSide.BUY,
            outcome=receipt.outcome,
            primary_reason_code=receipt.primary_reason_code,
            original_quantity=original_qty,
            executed_quantity=executed_qty,
            protected_quantity=protected_qty,
            reference_price=ref_price,
            morning_price=morning_price,
            estimated_delta=estimated_delta,
            currency=receipt.symbol.exchange.currency,
            decided_at_utc=receipt.decided_at_utc,
            valuation_status="valued" if row_valuation == "valued" else "pending_quote",
        )

    @staticmethod
    def _build_digest_alert(digest: SleepMorningDigest) -> AlertEvent:
        total_blocked = digest.blocked_buy_count + digest.macro_blackout_block_count
        details: dict[str, str] = {
            "kst_date": digest.kst_date,
            "blocked_buys": str(total_blocked),
            "macro_blackout_blocks": str(digest.macro_blackout_block_count),
            "capped_buys": str(digest.capped_buy_count),
            "protective_sells": str(digest.protective_sell_count),
            "valuation_status": digest.valuation_status,
        }
        if digest.estimated_delta_usd is not None:
            details["estimated_delta_usd"] = str(digest.estimated_delta_usd)
        if digest.estimated_delta_krw is not None:
            details["estimated_delta_krw"] = str(digest.estimated_delta_krw)

        return AlertEvent(
            kind="sleep_morning_digest",
            severity=AlertSeverity.INFO,
            title=f"Sleep Mode Morning Summary ({digest.kst_date} KST)",
            message=(
                f"Overnight Sleep Mode blocked {total_blocked} buy(s), "
                f"capped {digest.capped_buy_count} buy(s), and allowed "
                f"{digest.protective_sell_count} protective sell(s)."
            ),
            details=details,
            occurred_at_utc=digest.generated_at_utc,
        )
