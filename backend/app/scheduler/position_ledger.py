"""Replays stored orders to prove how the whole position of a stock was bought (B.1).

The trailing stop of a strategy that sells the whole position asks this. The replay must explain
the account's share count and cost. A strategy that sells only its own shares needs no such proof
(`strategy_shares.py`).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.domain.models import OrderRecord, OrderSide
from app.scheduler.strategy_shares import Part, Purchase, may_still_fill, order_day
from app.workflow.registry import PeakUnknown

_ZERO = Decimal("0")
_ONE = Decimal("1")

# Brokers round the average cost and may add their commission to it.
_COST_TOLERANCE = Decimal("0.01")
# A smaller change of the share count is not told apart from a trade made elsewhere.
_SMALLEST_SPLIT = Decimal("0.03")


@dataclass
class _Ledger:
    """What the orders so far say about the account."""

    whole: Part = field(default_factory=Part)
    explained: bool = True

    def restate(self, shares: Decimal) -> None:
        """The account holds another number of shares than the orders add up to.

        Taken for a split here. A split keeps the total cost, which is compared at the end.
        """
        if shares == _ZERO:
            self.whole.clear()
            self.explained = True
            return
        if self.whole.shares == _ZERO:
            # Held since before the first order that is known here. Nobody knows their cost.
            self.explained = False
            self.whole.shares = shares
            return
        ratio = shares / self.whole.shares
        if abs(ratio - _ONE) < _SMALLEST_SPLIT or not all(
            purchase.has_mode for purchase in self.whole.purchases
        ):
            self.explained = False
        self.whole.split(ratio)
        self.whole.shares = shares

    def buy(self, order: OrderRecord, day: date) -> None:
        if self.whole.shares == _ZERO:
            self.explained = True
        self.whole.buy(order, day)

    def sell(self, quantity: Decimal) -> None:
        if quantity >= self.whole.shares:
            self.explained = True
        self.whole.sell(quantity)


def _replay(orders: Sequence[OrderRecord]) -> _Ledger:
    """The share count follows what the account held when each order was sent."""
    ledger = _Ledger()
    # Fills of the same day may not have reached the account when a later order was sent.
    current: date | None = None
    bought = sold = _ZERO
    for order in orders:
        day = order_day(order)
        if day != current:
            current, bought, sold = day, _ZERO, _ZERO
        before = order.held_qty_before
        if (
            before is not None
            and not ledger.whole.shares - bought <= before <= ledger.whole.shares + sold
        ):
            ledger.restate(before)
        if order.filled_qty == _ZERO:
            continue
        if order.side is OrderSide.BUY:
            ledger.buy(order, day)
            bought += order.filled_qty
        else:
            ledger.sell(order.filled_qty)
            sold += order.filled_qty
    return ledger


def _match_account(
    ledger: _Ledger,
    orders: Sequence[OrderRecord],
    *,
    held: Decimal,
    avg_cost: Decimal,
    today: date,
) -> PeakUnknown | None:
    """Compare the replay with the account. None when the orders explain all of its shares."""
    whole = ledger.whole
    pending = [order for order in orders if may_still_fill(order)]
    if not (whole.purchases and ledger.explained):
        if pending:
            return PeakUnknown.ORDER_UNCONFIRMED
        return (
            PeakUnknown.HOLDING_NOT_EXPLAINED if whole.purchases else PeakUnknown.NO_OPENING_ORDER
        )
    if held != whole.shares:
        # KIS orders expire with their session, so only today's can still explain a difference.
        due = [
            order
            for order in pending
            if order_day(order) == today
            and order.side is (OrderSide.BUY if held > whole.shares else OrderSide.SELL)
        ]
        missing = abs(held - whole.shares)
        if missing > sum((order.quantity - order.filled_qty for order in due), _ZERO):
            if held == _ZERO:
                return PeakUnknown.HOLDING_NOT_EXPLAINED
            ledger.restate(held)
            if whole.cost is None:
                ledger.explained = False
        elif held < whole.shares:
            ledger.sell(missing)
        else:
            price = due[-1].reference_price
            whole.shares += missing
            whole.cost = (
                whole.cost + missing * price
                if whole.cost is not None and price is not None
                else None
            )
    if whole.cost is not None and abs(held * avg_cost - whole.cost) > whole.cost * _COST_TOLERANCE:
        ledger.explained = False
    if ledger.explained:
        return None
    return PeakUnknown.ORDER_UNCONFIRMED if pending else PeakUnknown.HOLDING_NOT_EXPLAINED


def purchases_of_position(
    orders: Sequence[OrderRecord], *, held: Decimal, avg_cost: Decimal, today: date
) -> list[Purchase] | PeakUnknown:
    """The purchases since the account last held none, oldest first.

    `orders` holds every order of one stock, oldest first. The result is proven by the shares held
    now and their average cost, so trades made outside SignalLoom give PeakUnknown.
    """
    ledger = _replay(orders)
    unknown = _match_account(ledger, orders, held=held, avg_cost=avg_cost, today=today)
    return ledger.whole.purchases if unknown is None else unknown
