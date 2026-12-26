"""BacktestBroker implementing BrokerAdapter for Backtest/Paper/Live parity (G.6, B.4)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from app.backtest.models import FeeModel, RejectedOrderRecord, SimulatedFill
from app.brokers.base import register_broker
from app.domain.errors import BrokerRejectedError
from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    Balance,
    BrokerOrderAck,
    Currency,
    LimitOrderSpec,
    OrderSide,
    OrderStatus,
    Position,
    Quote,
    Symbol,
    TradingMode,
)
from app.workflow.exit_signal import ExitUrgency, exit_urgency
from app.workflow.models import OHLCVBar
from app.workflow.registry import HoldingUnclear, StrategyHolding

ZERO = Decimal("0")
ONE = Decimal("1")
QUANT_4 = Decimal("0.0001")


def _q4(value: Decimal) -> Decimal:
    return value.quantize(QUANT_4, rounding=ROUND_HALF_UP)


@dataclass
class _PositionLot:
    symbol: Symbol
    quantity: Decimal
    avg_cost: Decimal
    currency: Currency
    buy_commission_total: Decimal = ZERO
    high_watermark: Decimal = ZERO


@dataclass(frozen=True)
class _QueuedOrder:
    broker_order_id: str
    order: ApprovedOrder


@dataclass(frozen=True)
class SettledOrder:
    """Outcome of a queued order; `fill` is None when the broker rejected it."""

    idempotency_key: str
    fill: SimulatedFill | None
    rejection_reason: str | None = None


@register_broker("backtest")
class BacktestBroker:
    """In-memory deterministic BrokerAdapter with KR/US fee, tax, and slippage simulation."""

    def __init__(
        self,
        *,
        initial_cash_krw: Decimal,
        initial_cash_usd: Decimal,
        kr_fees: FeeModel,
        us_fees: FeeModel,
        fill_timing: Literal["next_open", "same_close"] = "next_open",
    ) -> None:
        self._cash: dict[Currency, Decimal] = {
            Currency.KRW: initial_cash_krw,
            Currency.USD: initial_cash_usd,
        }
        self._peak_equity: dict[Currency, Decimal] = {
            Currency.KRW: initial_cash_krw,
            Currency.USD: initial_cash_usd,
        }
        self._daily_pnl: dict[Currency, Decimal] = {
            Currency.KRW: ZERO,
            Currency.USD: ZERO,
        }
        self._fees: dict[Currency, FeeModel] = {
            Currency.KRW: kr_fees,
            Currency.USD: us_fees,
        }
        self._fill_timing = fill_timing
        self._positions: dict[Symbol, _PositionLot] = {}
        self._latest_bars: dict[Symbol, OHLCVBar] = {}
        self._current_time: datetime = datetime(1970, 1, 1, tzinfo=UTC)
        self._current_day: date | None = None
        self._order_seq = 0
        self._pending_orders: list[_QueuedOrder] = []
        self._fills: list[SimulatedFill] = []
        self._deferred_rejections: list[RejectedOrderRecord] = []
        self._last_exits: dict[Symbol, datetime] = {}
        self._last_protective_exits: dict[Symbol, datetime] = {}

    @classmethod
    def from_persisted_state(
        cls,
        *,
        cash_krw: Decimal,
        cash_usd: Decimal,
        peak_equity_krw: Decimal,
        peak_equity_usd: Decimal,
        daily_pnl_krw: Decimal,
        daily_pnl_usd: Decimal,
        positions: tuple[Position, ...],
        kr_fees: FeeModel,
        us_fees: FeeModel,
        fill_timing: Literal["next_open", "same_close"] = "same_close",
        order_seq: int = 0,
        current_day: date | None = None,
        last_exits: dict[Symbol, datetime] | None = None,
    ) -> BacktestBroker:
        """Hydrate an isolated BacktestBroker from persisted shadow ledger state."""
        broker = cls(
            initial_cash_krw=cash_krw,
            initial_cash_usd=cash_usd,
            kr_fees=kr_fees,
            us_fees=us_fees,
            fill_timing=fill_timing,
        )
        broker._peak_equity[Currency.KRW] = peak_equity_krw
        broker._peak_equity[Currency.USD] = peak_equity_usd
        broker._daily_pnl[Currency.KRW] = daily_pnl_krw
        broker._daily_pnl[Currency.USD] = daily_pnl_usd
        broker._order_seq = order_seq
        broker._current_day = current_day
        broker._last_exits = dict(last_exits or {})
        # The caller's records do not say why it sold, so every exit counts as a protective one.
        broker._last_protective_exits = dict(last_exits or {})
        for pos in positions:
            if pos.quantity <= ZERO:
                continue
            hwm = pos.high_watermark if pos.high_watermark is not None else max(pos.avg_cost, pos.last_price)
            broker._positions[pos.symbol] = _PositionLot(
                symbol=pos.symbol,
                quantity=pos.quantity,
                avg_cost=pos.avg_cost,
                currency=pos.currency,
                high_watermark=hwm,
            )
        return broker

    @property
    def order_seq(self) -> int:
        return self._order_seq

    @property
    def name(self) -> str:
        return "backtest"

    @property
    def mode(self) -> TradingMode:
        return TradingMode.BACKTEST

    @property
    def fills(self) -> tuple[SimulatedFill, ...]:
        return tuple(self._fills)

    @property
    def deferred_rejections(self) -> tuple[RejectedOrderRecord, ...]:
        return tuple(self._deferred_rejections)

    def advance_bar(
        self, bars_at_ts: dict[Symbol, OHLCVBar], timestamp_utc: datetime
    ) -> tuple[SettledOrder, ...]:
        """Advance the simulated clock, fill queued next_open orders, and return those settled."""
        settled: list[SettledOrder] = []
        ts = timestamp_utc.astimezone(UTC)
        if self._current_day is None or ts.date() != self._current_day:
            self._daily_pnl[Currency.KRW] = ZERO
            self._daily_pnl[Currency.USD] = ZERO
            self._current_day = ts.date()

        self._current_time = ts
        for sym, bar in bars_at_ts.items():
            self._latest_bars[sym] = bar
            lot = self._positions.get(sym)
            if lot is not None and lot.quantity > ZERO:
                lot.high_watermark = max(lot.high_watermark, bar.high, bar.close)

        if self._fill_timing == "next_open" and self._pending_orders:
            still_pending: list[_QueuedOrder] = []
            for queued in self._pending_orders:
                sym = queued.order.intent.symbol
                sym_bar = bars_at_ts.get(sym)
                if sym_bar is None:
                    still_pending.append(queued)
                    continue
                try:
                    fill = self._execute_against_bar(
                        queued.broker_order_id, queued.order, sym_bar, use_open=True
                    )
                    settled.append(SettledOrder(queued.order.idempotency_key, fill))
                except BrokerRejectedError as exc:
                    self._deferred_rejections.append(
                        RejectedOrderRecord(
                            timestamp_utc=ts,
                            symbol=sym,
                            side=queued.order.intent.side,
                            quantity=queued.order.intent.quantity,
                            reason=str(exc),
                        )
                    )
                    settled.append(SettledOrder(queued.order.idempotency_key, None, str(exc)))
            self._pending_orders = still_pending

        self._update_peak_equity()
        return tuple(settled)

    def _update_peak_equity(self) -> None:
        for currency in (Currency.KRW, Currency.USD):
            eq = self._compute_equity(currency)
            if eq > self._peak_equity[currency]:
                self._peak_equity[currency] = eq

    def _compute_equity(self, currency: Currency) -> Decimal:
        total = self._cash[currency]
        for sym, lot in self._positions.items():
            if lot.currency != currency or lot.quantity <= ZERO:
                continue
            bar = self._latest_bars.get(sym)
            mark = bar.close if bar is not None else lot.avg_cost
            total += lot.quantity * mark
        return total

    async def get_quote(self, symbol: Symbol) -> Quote:
        bar = self._latest_bars.get(symbol)
        if bar is None:
            raise BrokerRejectedError(f"No market bar available for {symbol.canonical}")
        return Quote(
            symbol=symbol,
            last_price=bar.close,
            currency=symbol.exchange.currency,
            volume=bar.volume,
            as_of_utc=bar.timestamp_utc,
        )

    async def get_account_snapshot(self) -> AccountSnapshot:
        balances: dict[Currency, Balance] = {}
        for currency in (Currency.KRW, Currency.USD):
            equity = self._compute_equity(currency)
            peak = max(self._peak_equity[currency], equity)
            balances[currency] = Balance(
                currency=currency,
                cash_available=self._cash[currency],
                total_equity=equity,
                daily_pnl=self._daily_pnl[currency],
                peak_equity=peak,
                as_of_utc=self._current_time,
            )

        positions: list[Position] = []
        for sym in sorted(self._positions, key=lambda s: s.canonical):
            lot = self._positions[sym]
            if lot.quantity <= ZERO:
                continue
            bar = self._latest_bars.get(sym)
            last_price = bar.close if bar is not None else lot.avg_cost
            positions.append(
                Position(
                    symbol=sym,
                    quantity=lot.quantity,
                    avg_cost=lot.avg_cost,
                    last_price=last_price,
                    currency=lot.currency,
                    high_watermark=max(lot.high_watermark, lot.avg_cost, last_price),
                )
            )
        return AccountSnapshot(balances=balances, positions=tuple(positions))

    async def last_exit_bar_utc(self, symbol: Symbol) -> datetime | None:
        return self._last_exits.get(symbol)

    async def last_protective_exit_bar_utc(
        self, symbol: Symbol, strategy_id: str
    ) -> datetime | None:
        return self._last_protective_exits.get(symbol)

    async def strategy_holdings(
        self,
        strategy_id: str,
        symbols: Sequence[Symbol],
        account: AccountSnapshot,
        *,
        as_of_utc: datetime,
    ) -> dict[Symbol, StrategyHolding]:
        """A simulated account trades one strategy, so every share in it is that strategy's."""
        waiting = [queued.order.intent for queued in self._pending_orders]
        found: dict[Symbol, StrategyHolding] = {}
        for symbol in symbols:
            position = account.position_for(symbol)
            open_ = [intent for intent in waiting if intent.symbol == symbol]
            found[symbol] = StrategyHolding(
                position.quantity if position is not None else ZERO,
                HoldingUnclear.ORDER_OPEN if open_ else None,
                reserved=sum(
                    (i.estimated_notional for i in open_ if i.side is OrderSide.BUY), ZERO
                ),
                buying=sum((i.quantity for i in open_ if i.side is OrderSide.BUY), ZERO),
                selling=sum((i.quantity for i in open_ if i.side is OrderSide.SELL), ZERO),
                avg_cost=position.avg_cost if position is not None else None,
            )
        return found

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        self._order_seq += 1
        broker_order_id = f"BT-{self._order_seq:06d}"

        if self._fill_timing == "next_open":
            self._pending_orders.append(_QueuedOrder(broker_order_id=broker_order_id, order=order))
            return BrokerOrderAck(
                broker_order_id=broker_order_id,
                status=OrderStatus.SUBMITTED,
                message="Queued for next_open fill",
                submitted_at_utc=self._current_time,
            )

        bar = self._latest_bars.get(order.intent.symbol)
        if bar is None:
            raise BrokerRejectedError(f"No bar loaded for {order.intent.symbol.canonical}")

        self._execute_against_bar(broker_order_id, order, bar, use_open=False)
        self._update_peak_equity()
        return BrokerOrderAck(
            broker_order_id=broker_order_id,
            status=OrderStatus.FILLED,
            message="Filled at same_close",
            submitted_at_utc=self._current_time,
        )

    async def cancel_order(self, symbol: Symbol, broker_order_id: str) -> BrokerOrderAck:
        before = len(self._pending_orders)
        self._pending_orders = [
            q for q in self._pending_orders if q.broker_order_id != broker_order_id
        ]
        if len(self._pending_orders) == before:
            raise BrokerRejectedError(
                f"Order {broker_order_id!r} for {symbol.canonical} is not pending."
            )
        return BrokerOrderAck(
            broker_order_id=broker_order_id,
            status=OrderStatus.CANCELLED,
            message="Cancelled queued backtest order",
            submitted_at_utc=self._current_time,
        )

    async def close(self) -> None:
        return None

    def _execute_against_bar(
        self,
        broker_order_id: str,
        approved: ApprovedOrder,
        bar: OHLCVBar,
        *,
        use_open: bool,
    ) -> SimulatedFill:
        intent = approved.intent
        currency = intent.symbol.exchange.currency
        fees = self._fees[currency]
        base_price = bar.open if use_open else bar.close

        if isinstance(intent.spec, LimitOrderSpec):
            limit_price = intent.spec.limit_price
            if intent.side == OrderSide.BUY:
                if bar.low > limit_price:
                    raise BrokerRejectedError(
                        f"limit_buy_not_touched (limit={limit_price}, bar_low={bar.low})"
                    )
                raw_price = min(base_price, limit_price)
            else:
                if bar.high < limit_price:
                    raise BrokerRejectedError(
                        f"limit_sell_not_touched (limit={limit_price}, bar_high={bar.high})"
                    )
                raw_price = max(base_price, limit_price)
        else:
            raw_price = base_price

        if intent.side == OrderSide.BUY:
            slipped = _q4(raw_price * (ONE + fees.slippage_rate))
            fill_price = (
                min(intent.spec.limit_price, slipped)
                if isinstance(intent.spec, LimitOrderSpec)
                else slipped
            )
            slippage_cost = _q4(max(ZERO, fill_price - raw_price) * intent.quantity)
            notional = fill_price * intent.quantity
            commission = _q4(notional * fees.commission_rate)
            tax = ZERO
            total_cost = notional + commission
            if total_cost > self._cash[currency]:
                raise BrokerRejectedError(
                    f"insufficient_cash (need={total_cost}, available={self._cash[currency]})"
                )
            self._cash[currency] -= total_cost
            existing = self._positions.get(intent.symbol)
            if existing is None or existing.quantity <= ZERO:
                self._positions[intent.symbol] = _PositionLot(
                    symbol=intent.symbol,
                    quantity=intent.quantity,
                    avg_cost=fill_price,
                    currency=currency,
                    buy_commission_total=commission,
                    high_watermark=max(fill_price, bar.close),
                )
            else:
                new_qty = existing.quantity + intent.quantity
                weighted_cost = (
                    (existing.avg_cost * existing.quantity) + (fill_price * intent.quantity)
                ) / new_qty
                self._positions[intent.symbol] = _PositionLot(
                    symbol=intent.symbol,
                    quantity=new_qty,
                    avg_cost=_q4(weighted_cost),
                    currency=currency,
                    buy_commission_total=existing.buy_commission_total + commission,
                    high_watermark=max(existing.high_watermark, fill_price, bar.close),
                )
            realized_pnl: Decimal | None = None
        else:
            existing = self._positions.get(intent.symbol)
            if existing is None or existing.quantity < intent.quantity:
                held = existing.quantity if existing is not None else ZERO
                raise BrokerRejectedError(
                    f"insufficient_position (sell={intent.quantity}, held={held})"
                )
            slipped = _q4(raw_price * (ONE - fees.slippage_rate))
            fill_price = (
                max(intent.spec.limit_price, slipped)
                if isinstance(intent.spec, LimitOrderSpec)
                else slipped
            )
            slippage_cost = _q4(max(ZERO, raw_price - fill_price) * intent.quantity)
            notional = fill_price * intent.quantity
            commission = _q4(notional * fees.commission_rate)
            tax = _q4(notional * fees.sell_tax_for(intent.symbol, self._current_time))
            proceeds = notional - commission - tax
            self._cash[currency] += proceeds

            allocated_buy_comm = (
                existing.buy_commission_total
                if intent.quantity >= existing.quantity
                else _q4(existing.buy_commission_total * (intent.quantity / existing.quantity))
            )
            realized_pnl = _q4(
                (fill_price - existing.avg_cost) * intent.quantity
                - allocated_buy_comm
                - commission
                - tax
            )
            self._daily_pnl[currency] += realized_pnl

            if exit_urgency(intent.rationale) is not ExitUrgency.RULE:
                self._last_protective_exits[intent.symbol] = self._current_time
            remaining_qty = existing.quantity - intent.quantity
            if remaining_qty <= ZERO:
                del self._positions[intent.symbol]
                self._last_exits[intent.symbol] = self._current_time
            else:
                self._positions[intent.symbol] = _PositionLot(
                    symbol=intent.symbol,
                    quantity=remaining_qty,
                    avg_cost=existing.avg_cost,
                    currency=currency,
                    buy_commission_total=max(ZERO, existing.buy_commission_total - allocated_buy_comm),
                    high_watermark=existing.high_watermark,
                )

        fill = SimulatedFill(
            broker_order_id=broker_order_id,
            idempotency_key=approved.idempotency_key,
            symbol=intent.symbol,
            side=intent.side,
            quantity=intent.quantity,
            fill_price=fill_price,
            commission=commission,
            tax=tax,
            slippage_cost=slippage_cost,
            realized_pnl=realized_pnl,
            filled_at_utc=self._current_time,
        )
        self._fills.append(fill)
        return fill
