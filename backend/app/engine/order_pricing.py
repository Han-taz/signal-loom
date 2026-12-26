"""Prices that an exchange accepts, and orders that fill at once where market orders do not exist."""

from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Literal

from app.domain.models import LimitOrderSpec, OrderIntent, OrderSide, Symbol

_ONE = Decimal("1")

# KRX quotation units since January 2023: prices below the bound move in this step. ETFs move in
# steps of 5 won or less, and every step here from 2,000 won on is a multiple of 5.
_KRX_STEPS = (
    (Decimal("2000"), Decimal("1")),
    (Decimal("5000"), Decimal("5")),
    (Decimal("20000"), Decimal("10")),
    (Decimal("50000"), Decimal("50")),
    (Decimal("200000"), Decimal("100")),
    (Decimal("500000"), Decimal("500")),
)
_KRX_TOP_STEP = Decimal("1000")

# How far past the last price a limit goes so that it fills like a market order. It fills at the
# best price on the book, so this bounds a sudden move and is no cost by itself. US brokers refuse
# prices that are about 10% or more away.
MARKETABLE_SELL_BAND = Decimal("0.03")
MARKETABLE_BUY_BAND = Decimal("0.01")

# KIS reserves cash for a KR market buy at the day's upper price limit: 30% above the previous
# close, and the price can already be 30% below it.
KR_MARKET_BUY_RESERVE = Decimal("1.3") / Decimal("0.7")


def price_step(symbol: Symbol, price: Decimal) -> Decimal:
    if not symbol.exchange.is_domestic_kr:
        return Decimal("0.01") if price >= _ONE else Decimal("0.0001")
    return next((step for bound, step in _KRX_STEPS if price < bound), _KRX_TOP_STEP)


def to_price_step(symbol: Symbol, price: Decimal, towards: Literal["up", "down"]) -> Decimal:
    """The nearest valid price in one direction, and never zero."""
    step = price_step(symbol, price)
    rounding = ROUND_CEILING if towards == "up" else ROUND_FLOOR
    return max(step, (price / step).to_integral_value(rounding=rounding) * step)


def marketable_limit(symbol: Symbol, side: OrderSide, last_price: Decimal) -> Decimal:
    if side is OrderSide.SELL:
        return to_price_step(symbol, last_price * (_ONE - MARKETABLE_SELL_BAND), "down")
    return to_price_step(symbol, last_price * (_ONE + MARKETABLE_BUY_BAND), "up")


def order_for_exchange(
    intent: OrderIntent, *, last_price: Decimal, cash: Decimal | None
) -> OrderIntent:
    """The intent as the broker takes it.

    KIS has no plain market order for US stocks, so one becomes a limit that fills at once. A KR
    market buy becomes one too when `cash` does not cover the broker's reserve for it. `cash` is
    None when it is unknown. A limit is moved to a valid price that is no worse for the user.
    """
    symbol = intent.symbol
    buying = intent.side is OrderSide.BUY
    if isinstance(intent.spec, LimitOrderSpec):
        price = to_price_step(symbol, intent.spec.limit_price, "down" if buying else "up")
        return intent.model_copy(update={"spec": LimitOrderSpec(limit_price=price)})
    if symbol.exchange.is_domestic_kr and (
        not buying
        or cash is None
        or cash >= intent.quantity * last_price * KR_MARKET_BUY_RESERVE
    ):
        return intent
    price = marketable_limit(symbol, intent.side, last_price)
    if buying and cash is not None and intent.quantity * price > cash:
        affordable = to_price_step(symbol, cash / intent.quantity, "down")
        price = max(affordable, to_price_step(symbol, last_price, "up"))
    return intent.model_copy(update={"spec": LimitOrderSpec(limit_price=price)})
