"""Values holdings at the exchange's last trade while its regular session is closed.

After hours the KIS balance states another venue's price. The quote, the daily bars, and every rule
use the exchange's own close, so a stock had two current prices and two values at once.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal

from app.domain.errors import BrokerError
from app.domain.models import AccountSnapshot, Currency, Quote, Symbol
from app.engine.market_hours import is_regular_market_open

logger = logging.getLogger(__name__)

_FRESH_SECONDS = 600.0
# One account read may wait this long for quotes. The next read continues with the others.
_BUDGET_SECONDS = 4.0


def _utc_now() -> datetime:
    return datetime.now(UTC)


class ClosingPrices:
    """Keeps one exchange quote per holding, and asks for it only between sessions."""

    def __init__(
        self,
        get_quote: Callable[[Symbol], Awaitable[Quote]],
        *,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._get_quote = get_quote
        self._clock = clock
        self._prices: dict[Symbol, tuple[float, Decimal]] = {}

    async def apply(self, snapshot: AccountSnapshot) -> AccountSnapshot:
        """The snapshot at exchange prices. A quote that fails keeps the balance's own price."""
        now = self._clock()
        deadline = time.monotonic() + _BUDGET_SECONDS
        moved: dict[Currency, Decimal] = {}
        positions = []
        for position in snapshot.positions:
            price = position.last_price
            if not is_regular_market_open(position.symbol.exchange, now):
                price = await self._price(position.symbol, deadline) or price
            moved[position.currency] = moved.get(position.currency, Decimal("0")) + (
                (price - position.last_price) * position.quantity
            )
            positions.append(position.model_copy(update={"last_price": price}))
        balances = {}
        for currency, balance in snapshot.balances.items():
            equity = max(Decimal("0"), balance.total_equity + moved.get(currency, Decimal("0")))
            balances[currency] = balance.model_copy(
                update={"total_equity": equity, "peak_equity": equity}
            )
        return AccountSnapshot(balances=balances, positions=tuple(positions))

    async def _price(self, symbol: Symbol, deadline: float) -> Decimal | None:
        known = self._prices.get(symbol)
        if known is not None and time.monotonic() - known[0] < _FRESH_SECONDS:
            return known[1]
        if time.monotonic() >= deadline:
            return None
        try:
            quote = await self._get_quote(symbol)
        except BrokerError as exc:
            logger.warning("No closing price for %s: %s", symbol.canonical, exc)
            return None
        self._prices[symbol] = (time.monotonic(), quote.last_price)
        return quote.last_price
