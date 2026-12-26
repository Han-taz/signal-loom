"""One current price per stock: holdings between sessions are valued at the exchange's close."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from app.brokers.kis.closing_prices import ClosingPrices
from app.domain.errors import BrokerUnavailableError
from app.domain.models import (
    AccountSnapshot,
    Balance,
    Currency,
    Exchange,
    Position,
    Quote,
    Symbol,
)

SAMSUNG = Symbol(exchange=Exchange.KRX, ticker="005930")
APPLE = Symbol(exchange=Exchange.NASDAQ, ticker="AAPL")
HOLIDAY = datetime(2026, 12, 25, 3, 0, tzinfo=UTC)
IN_SESSION = datetime(2026, 12, 24, 3, 0, tzinfo=UTC)


def _snapshot() -> AccountSnapshot:
    def balance(currency: Currency, equity: str) -> Balance:
        return Balance(
            currency=currency,
            cash_available=Decimal("9055466"),
            total_equity=Decimal(equity),
            peak_equity=Decimal(equity),
            as_of_utc=HOLIDAY,
        )

    def position(symbol: Symbol, last: str, currency: Currency) -> Position:
        return Position(
            symbol=symbol,
            quantity=Decimal("5"),
            avg_cost=Decimal("100"),
            last_price=Decimal(last),
            currency=currency,
        )

    return AccountSnapshot(
        balances={
            Currency.KRW: balance(Currency.KRW, "9973966"),
            Currency.USD: balance(Currency.USD, "1000"),
        },
        positions=(
            position(SAMSUNG, "183700", Currency.KRW),
            position(APPLE, "200", Currency.USD),
        ),
    )


class _Quotes:
    def __init__(self) -> None:
        self.asked: list[Symbol] = []

    async def __call__(self, symbol: Symbol) -> Quote:
        self.asked.append(symbol)
        if symbol == APPLE:
            raise BrokerUnavailableError("down")
        return Quote(
            symbol=symbol,
            last_price=Decimal("183900"),
            currency=Currency.KRW,
            volume=1,
            as_of_utc=HOLIDAY,
        )


async def test_holdings_and_equity_use_the_close_between_sessions() -> None:
    quotes = _Quotes()
    prices = ClosingPrices(quotes, clock=lambda: HOLIDAY)
    snapshot = await prices.apply(_snapshot())
    assert [p.last_price for p in snapshot.positions] == [Decimal("183900"), Decimal("200")]
    assert snapshot.balances[Currency.KRW].total_equity == Decimal("9974966")
    assert snapshot.balances[Currency.KRW].cash_available == Decimal("9055466")
    # A failed quote keeps the broker's own price and value.
    assert snapshot.balances[Currency.USD].total_equity == Decimal("1000")

    await prices.apply(_snapshot())
    assert quotes.asked.count(SAMSUNG) == 1


async def test_a_running_session_costs_no_extra_request() -> None:
    quotes = _Quotes()
    before = _snapshot()
    assert await ClosingPrices(quotes, clock=lambda: IN_SESSION).apply(
        before.model_copy(update={"positions": before.positions[:1]})
    ) == before.model_copy(update={"positions": before.positions[:1]})
    assert quotes.asked == []
