"""Persisted account risk state hydration (HWM/daily PnL) and open-order exposure (G.6, B.2)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from app.db.store import StateStore
from app.domain.models import (
    AccountSnapshot,
    Balance,
    Currency,
    OrderSide,
    Symbol,
    TradingMode,
)

_KR_TZ = ZoneInfo("Asia/Seoul")
_US_TZ = ZoneInfo("America/New_York")
ZERO = Decimal("0")


class OpenOrderExposure(BaseModel):
    """Unfilled in-flight order exposure reserved prior to RiskManager approval."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    reserved_buy_notional_by_currency: dict[Currency, Decimal] = Field(default_factory=dict)
    reserved_buy_notional_by_symbol: dict[str, Decimal] = Field(default_factory=dict)
    reserved_buy_notional_by_underlying: dict[str, Decimal] = Field(default_factory=dict)
    reserved_sell_qty_by_symbol: dict[str, Decimal] = Field(default_factory=dict)

    def reserved_buy_cash(self, currency: Currency) -> Decimal:
        return self.reserved_buy_notional_by_currency.get(currency, ZERO)

    def reserved_buy_symbol(self, canonical_symbol: str) -> Decimal:
        return self.reserved_buy_notional_by_symbol.get(canonical_symbol, ZERO)

    def reserved_buy_underlying(self, symbol: Symbol) -> Decimal:
        """Return reserved BUY notional aggregated across venues sharing ticker+currency (P1-05)."""
        key = f"{symbol.exchange.currency.value}:{symbol.ticker}"
        if key in self.reserved_buy_notional_by_underlying:
            return self.reserved_buy_notional_by_underlying[key]
        return self.reserved_buy_notional_by_symbol.get(symbol.canonical, ZERO)

    def reserved_sell_qty(self, canonical_symbol: str) -> Decimal:
        return self.reserved_sell_qty_by_symbol.get(canonical_symbol, ZERO)


async def compute_open_order_exposure(
    store: StateStore,
    *,
    exclude_idempotency_key: str | None = None,
) -> OpenOrderExposure:
    """Aggregate remaining notional/qty across ALL non-terminal persisted orders (P1-01, P1-05)."""
    open_orders = await store.list_open_orders_for_risk(limit=None)
    buy_by_ccy: dict[Currency, Decimal] = {}
    buy_by_sym: dict[str, Decimal] = {}
    buy_by_underlying: dict[str, Decimal] = {}
    sell_by_sym: dict[str, Decimal] = {}

    for order in open_orders:
        if exclude_idempotency_key and order.idempotency_key == exclude_idempotency_key:
            continue
        remaining = max(ZERO, order.quantity - order.filled_qty)
        if remaining <= ZERO:
            continue
        canonical = order.symbol.canonical
        if order.side == OrderSide.BUY:
            unit_price = (
                order.limit_price
                or order.reference_price
                or order.avg_fill_price
                or ZERO
            )
            notional = remaining * unit_price
            ccy = order.symbol.exchange.currency
            underlying_key = f"{ccy.value}:{order.symbol.ticker}"
            buy_by_ccy[ccy] = buy_by_ccy.get(ccy, ZERO) + notional
            buy_by_sym[canonical] = buy_by_sym.get(canonical, ZERO) + notional
            buy_by_underlying[underlying_key] = buy_by_underlying.get(underlying_key, ZERO) + notional
        else:
            sell_by_sym[canonical] = sell_by_sym.get(canonical, ZERO) + remaining

    return OpenOrderExposure(
        reserved_buy_notional_by_currency=buy_by_ccy,
        reserved_buy_notional_by_symbol=buy_by_sym,
        reserved_buy_notional_by_underlying=buy_by_underlying,
        reserved_sell_qty_by_symbol=sell_by_sym,
    )


def _local_trading_date(currency: Currency, now_utc: datetime) -> str:
    tz = _KR_TZ if currency == Currency.KRW else _US_TZ
    return now_utc.astimezone(tz).date().isoformat()


class AccountRiskHydrator:
    """Hydrates broker AccountSnapshots with persisted high-water marks and daily PnL."""

    def __init__(self, store: StateStore) -> None:
        self._store = store

    async def hydrate(
        self,
        snapshot: AccountSnapshot,
        *,
        mode: TradingMode,
        now_utc: datetime | None = None,
    ) -> AccountSnapshot:
        """Persist & inject monotonic peak_equity and local-day daily_pnl per currency."""
        if mode == TradingMode.BACKTEST:
            return snapshot

        ts = (now_utc or datetime.now(UTC)).astimezone(UTC)
        hydrated_balances: dict[Currency, Balance] = {}

        for currency, bal in snapshot.balances.items():
            trading_date = _local_trading_date(currency, ts)
            opening, peak = await self._store.hydrate_equity_hwm(
                mode=mode,
                currency=currency,
                trading_date=trading_date,
                candidate_peak=bal.peak_equity,
                current_equity=bal.total_equity,
                updated_at_utc=ts,
            )

            computed_daily_pnl = bal.total_equity - opening
            # Preserve an explicit broker-reported daily_pnl if the persisted delta is zero
            # and the broker explicitly gave a non-zero value.
            daily_pnl = (
                computed_daily_pnl
                if computed_daily_pnl != ZERO or bal.daily_pnl == ZERO
                else bal.daily_pnl
            )
            hydrated_balances[currency] = bal.model_copy(
                update={
                    "daily_pnl": daily_pnl,
                    "peak_equity": peak,
                }
            )

        # Hydrate persisted position high-water marks for trailing stop parity
        hydrated_positions = []
        for pos in snapshot.positions:
            existing_hwm = await self._store.get_position_watermark(
                mode=mode, symbol=pos.symbol
            )
            candidates = [pos.avg_cost, pos.last_price]
            if pos.high_watermark is not None:
                candidates.append(pos.high_watermark)
            if existing_hwm is not None:
                candidates.append(existing_hwm)
            next_hwm = max(candidates)
            if pos.quantity > ZERO:
                await self._store.upsert_position_watermark(
                    mode=mode,
                    symbol=pos.symbol,
                    high_watermark=next_hwm,
                    updated_at_utc=ts,
                )
            hydrated_positions.append(pos.model_copy(update={"high_watermark": next_hwm}))

        return AccountSnapshot(
            balances=hydrated_balances,
            positions=tuple(hydrated_positions),
        )

    async def reset(
        self,
        snapshot: AccountSnapshot,
        *,
        mode: TradingMode,
        currency: Currency,
        now_utc: datetime | None = None,
    ) -> AccountSnapshot:
        """Explicitly reset opening & peak equity to current equity for one currency."""
        ts = (now_utc or datetime.now(UTC)).astimezone(UTC)
        bal = snapshot.balances.get(currency)
        if bal is not None:
            trading_date = _local_trading_date(currency, ts)
            await self._store.upsert_equity_hwm(
                mode=mode,
                currency=currency,
                trading_date=trading_date,
                opening_equity=bal.total_equity,
                peak_equity=bal.total_equity,
                last_equity=bal.total_equity,
                updated_at_utc=ts,
            )
        return await self.hydrate(snapshot, mode=mode, now_utc=ts)
