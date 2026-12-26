"""Records account equity once a day per currency (B.2, G.6)."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from app.brokers.base import BrokerAdapter
from app.db.account_history import AccountHistoryStore, DailyEquity
from app.domain.errors import BrokerError
from app.domain.models import Currency
from app.engine.market_calendar import Market, is_trading_day, market_timezone, session_end

logger = logging.getLogger(__name__)

_MARKETS: dict[Currency, Market] = {Currency.KRW: "kr", Currency.USD: "us"}
_AFTER_CLOSE = timedelta(minutes=15)
_RETRY_AFTER = timedelta(minutes=10)


class AccountHistoryRecorder:
    """Writes an interim value early in the day and the final one after the close.

    Each market needs at most two successful broker reads a day. A failed read waits ten minutes.
    """

    def __init__(self, *, history: AccountHistoryStore, broker: BrokerAdapter) -> None:
        self._history = history
        self._broker = broker
        self._not_before: datetime | None = None
        # Reads that found no balance in a currency; the same read is not repeated that day.
        self._absent: set[tuple[Currency, date, bool]] = set()

    async def maybe_record(self, now: datetime) -> list[Currency]:
        """Record every currency that is due and return those that were written."""
        if self._not_before is not None and now < self._not_before:
            return []
        due = [
            entry for currency in _MARKETS if (entry := await self._due(currency, now)) is not None
        ]
        if not due:
            return []
        try:
            snapshot = await self._broker.get_account_snapshot()
        except BrokerError as exc:
            logger.warning("Account history read failed; retrying later: %s", exc)
            self._not_before = now + _RETRY_AFTER
            return []
        self._not_before = None
        written: list[Currency] = []
        for currency, day, is_final in due:
            balance = snapshot.balances.get(currency)
            if balance is None:
                self._absent.add((currency, day, is_final))
                continue
            await self._history.record(
                currency,
                DailyEquity(
                    date=day,
                    equity=balance.total_equity,
                    cash=balance.cash_available,
                    is_final=is_final,
                    captured_at_utc=now,
                ),
            )
            written.append(currency)
        return written

    async def _due(self, currency: Currency, now: datetime) -> tuple[Currency, date, bool] | None:
        market = _MARKETS[currency]
        day = now.astimezone(market_timezone(market)).date()
        closed_at = session_end(market, day)
        is_final = closed_at is not None and now >= closed_at + _AFTER_CLOSE
        entry = (currency, day, is_final)
        if entry in self._absent:
            return None
        days = await self._history.days(currency)
        today = days[-1] if days and days[-1].date == day else None
        if today is None:
            # The first record may fall on a holiday, so that history starts at installation.
            return entry if is_trading_day(market, day) or not days else None
        return entry if is_final and not today.is_final else None
