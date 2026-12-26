"""What the broker's order list and the account said about each stock (B.1).

The list holds every order of the account, also those of other programs and of the owner's KIS app.
`scheduler/strategy_shares.py` decides from these records which shares belong to a strategy.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

import aiosqlite

from app.db.store import StateStore, stock_key
from app.domain.models import BrokerOrderFill, OrderSide, OrderStatus, Symbol, TradingMode
from app.engine.market_calendar import Market, market_timezone
from app.engine.market_hours import exchange_trading_date

_ZERO = Decimal("0")
# A list that was this slow once may be so again for as long.
_LAG_MEMORY = timedelta(days=7)
_SHORTEST_PATIENCE = timedelta(minutes=6)
# After this long a trade is missing from the list, not late.
_LONGEST_LAG = timedelta(minutes=15)
# Between two requests for a list that cannot be read.
_SHORTEST_PAUSE = timedelta(seconds=30)
_LONGEST_PAUSE = timedelta(minutes=5)


class ShareEventKind(StrEnum):
    """What changed the share count without an order of this app. `amount` differs by kind."""

    SPLIT = "split"  # new shares for each old one
    LOST = "lost"  # shares that left without any listed order
    UNKNOWN = "unknown"  # the account changed in a way that no list explained; amount is 0
    LIMIT = "limit"  # all the shares the account held, fewer than the strategies bought
    STATED = "stated"  # the owner said how many shares the strategy has


@dataclass(frozen=True)
class ShareEvent:
    at_utc: datetime
    kind: ShareEventKind
    amount: Decimal
    strategy_id: str = ""


@dataclass(frozen=True)
class ListedOrder:
    """One order in the broker's list, whoever sent it."""

    number: str
    stock: str
    side: OrderSide
    quantity: Decimal
    filled: Decimal
    price: Decimal | None
    ordered_at_utc: datetime
    is_open: bool
    # The fills that the account's last explained state contains. None when the order was not listed
    # at that time.
    counted: Decimal | None
    counted_price: Decimal | None
    # Our own order, sent after the last look whatever the broker's clock says.
    is_new: bool = False


@dataclass(frozen=True)
class AccountLook:
    """The state of a stock in the account that later changes are measured from."""

    at_utc: datetime
    held: Decimal
    # None when only the record of an order says how many shares there were.
    avg_cost: Decimal | None
    # The list accounted for every share. If not, the account may contain fills it did not show yet.
    explained: bool
    # Since when the account differs from that, and what the list had said then.
    odd_since_utc: datetime | None = None
    odd_listed: str = ""
    # The account itself was different, and not only the list ahead of it.
    odd_seen: bool = False


@dataclass(frozen=True)
class ListState:
    """How far the stored part of a market's order list reaches, and how late it can be."""

    covered_from: date | None = None
    read_at_utc: datetime | None = None
    lag: timedelta = timedelta(0)
    # Since when no request has been answered, and when to ask again.
    failed_since_utc: datetime | None = None
    retry_at_utc: datetime | None = None

    @property
    def patience(self) -> timedelta:
        """After this long, what the list does not show is not coming."""
        return max(_SHORTEST_PATIENCE, 2 * self.lag + timedelta(minutes=1))


@dataclass(frozen=True)
class ShareStatus:
    """What the owner sees about one stock of a strategy."""

    strategy_id: str
    symbol: str
    bought: Decimal
    guarded: Decimal
    # Why `guarded` is smaller, or why nothing can be sold now. Empty when all is well.
    reason: str
    updated_at_utc: datetime
    told_reason: str = ""
    # What the strategy paid for a share, which its stops compare with. None when an order lacks its price.
    avg_cost: Decimal | None = None
    # Changes whenever something may have taken shares. The owner's word is about one state.
    state: str = ""


def _time(value: object) -> datetime | None:
    return datetime.fromisoformat(str(value)) if value is not None else None


def _number(value: object) -> Decimal | None:
    return Decimal(str(value)) if value is not None else None


_Read = tuple[date, datetime]


def _read_of(row: aiosqlite.Row) -> _Read | None:
    if not row["covered_from"] or not row["read_at_utc"]:
        return None
    return date.fromisoformat(row["covered_from"]), datetime.fromisoformat(row["read_at_utc"])


def _joined(market: Market, reads: Iterable[_Read | None]) -> _Read | None:
    """What some reads of the list cover together, up to the newest. The day of a read is complete
    only up to that moment, so two reads must share a day."""
    found = sorted((read for read in reads if read is not None), key=lambda read: read[1], reverse=True)
    if not found:
        return None
    covered, read_at = found[0]
    for first, at in found[1:]:
        if at.astimezone(market_timezone(market)).date() >= covered:
            covered = min(covered, first)
    return covered, read_at


def _scope(market: str, symbol: Symbol | None) -> str:
    """The key of `broker_lists`: a whole market, or one stock of it."""
    return market if symbol is None else f"{market}/{stock_key(symbol)}"


def market_key(symbol: Symbol) -> str:
    return "kr" if symbol.exchange.is_domestic_kr else "us"


class ShareRecords:
    def __init__(self, store: StateStore, mode: TradingMode) -> None:
        self._store = store
        self._mode = mode.value

    # -- The broker's order list

    async def list_state(self, market: Market, *, now: datetime, symbol: Symbol | None = None) -> ListState:
        """For a `symbol`, what its own reads and those of the whole market cover together."""
        rows = {
            str(row["market"]): row
            for row in await self._store.fetch_all(
                "SELECT * FROM broker_lists WHERE mode = ? AND market IN (?, ?)",
                (self._mode, market, _scope(market, symbol)),
            )
        }
        covered, read_at = _joined(market, map(_read_of, rows.values())) or (None, None)
        row = rows.get(market)
        if row is None:
            return ListState(covered, read_at)
        measured = _time(row["lag_at_utc"])
        recent = measured is not None and now - measured < _LAG_MEMORY
        return ListState(
            covered_from=covered,
            read_at_utc=read_at,
            lag=timedelta(seconds=float(row["lag_seconds"]) if recent else 0),
            failed_since_utc=_time(row["failed_since_utc"]),
            retry_at_utc=_time(row["retry_at_utc"]),
        )

    async def note_failure(self, market: Market, *, now: datetime) -> None:
        """Ask again after as long as it has failed, within limits."""
        failed = (await self.list_state(market, now=now)).failed_since_utc or now
        retry = now + min(max(now - failed, _SHORTEST_PAUSE), _LONGEST_PAUSE)
        await self._store.execute_autocommit(
            """
            INSERT INTO broker_lists (mode, market, failed_since_utc, retry_at_utc) VALUES (?, ?, ?, ?)
            ON CONFLICT (mode, market) DO UPDATE SET
                failed_since_utc = excluded.failed_since_utc, retry_at_utc = excluded.retry_at_utc
            """,
            (self._mode, market, failed.astimezone(UTC).isoformat(), retry.astimezone(UTC).isoformat()),
        )

    async def note_lag(self, market: Market, lag: timedelta, *, now: datetime) -> None:
        """The list showed something this late, or still does not after this long."""
        lag = min(lag, _LONGEST_LAG)
        if lag <= (await self.list_state(market, now=now)).lag:
            return
        await self._store.execute_autocommit(
            """
            INSERT INTO broker_lists (mode, market, lag_seconds, lag_at_utc) VALUES (?, ?, ?, ?)
            ON CONFLICT (mode, market) DO UPDATE SET
                lag_seconds = excluded.lag_seconds, lag_at_utc = excluded.lag_at_utc
            """,
            (self._mode, market, lag.total_seconds(), now.astimezone(UTC).isoformat()),
        )

    async def save_list(
        self, market: Market, rows: Iterable[BrokerOrderFill], *, covered_from: date, read_at: datetime,
        symbol: Symbol | None = None,
    ) -> None:  # fmt: skip
        """Store the orders of the market, or of one stock, which are complete from `covered_from` to
        `read_at` now. A fill count only ever grows."""
        values = []
        for row in rows:
            if row.is_amendment and not row.filled_qty:
                continue  # a cancellation, which trades nothing
            at = (row.ordered_at_utc or read_at).astimezone(UTC)
            day = exchange_trading_date(row.symbol.exchange, at) if row.ordered_at_utc else ""
            is_open = row.status in (OrderStatus.SUBMITTED, OrderStatus.PARTIALLY_FILLED)
            values.append((
                self._mode, market, str(day), row.broker_order_id.strip().lstrip("0") or "0",
                stock_key(row.symbol), row.side.value, str(row.order_qty), str(row.filled_qty),
                str(row.avg_fill_price) if row.avg_fill_price is not None else None,
                at.isoformat(), int(is_open),
            ))  # fmt: skip
        async with self._store.transaction() as conn:
            await conn.executemany(
                """
                INSERT INTO broker_orders (
                    mode, market, order_date, number, stock, side, quantity, filled, price,
                    ordered_at_utc, is_open
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (mode, market, order_date, number, stock, side) DO UPDATE SET
                    is_open = excluded.is_open, quantity = excluded.quantity,
                    price = CASE WHEN CAST(excluded.filled AS REAL) >= CAST(filled AS REAL)
                                 THEN excluded.price ELSE price END,
                    filled = CASE WHEN CAST(excluded.filled AS REAL) >= CAST(filled AS REAL)
                                  THEN excluded.filled ELSE filled END
                """,
                values,
            )
            async with conn.execute(
                "SELECT * FROM broker_lists WHERE mode = ? AND market = ?", (self._mode, _scope(market, symbol))
            ) as cur:
                stored = await cur.fetchone()
            # Another reader may have got further meanwhile.
            joined = _joined(market, [(covered_from, read_at), _read_of(stored) if stored is not None else None])
            assert joined is not None
            await conn.execute(
                """
                INSERT INTO broker_lists (mode, market, covered_from, read_at_utc) VALUES (?, ?, ?, ?)
                ON CONFLICT (mode, market) DO UPDATE SET
                    covered_from = excluded.covered_from, read_at_utc = excluded.read_at_utc
                """,
                (
                    self._mode, _scope(market, symbol), joined[0].isoformat(),
                    joined[1].astimezone(UTC).isoformat(),
                ),
            )
            await conn.execute(
                """
                UPDATE broker_lists SET failed_since_utc = NULL, retry_at_utc = NULL
                WHERE mode = ? AND market = ?
                """,
                (self._mode, market),
            )  # fmt: skip

    async def listed_orders(
        self, *, symbol: Symbol | None = None, market: str | None = None, since: datetime | None = None
    ) -> list[ListedOrder]:
        rows = await self._store.fetch_all(
            """
            SELECT * FROM broker_orders
            WHERE mode = :mode AND (:stock IS NULL OR stock = :stock)
              AND (:market IS NULL OR market = :market) AND ordered_at_utc >= :since
            ORDER BY ordered_at_utc, rowid
            """,
            {
                "mode": self._mode, "stock": stock_key(symbol) if symbol is not None else None,
                "market": market, "since": since.astimezone(UTC).isoformat() if since else "",
            },
        )  # fmt: skip
        return [
            ListedOrder(
                number=str(row["number"]),
                stock=str(row["stock"]),
                side=OrderSide(str(row["side"])),
                quantity=Decimal(str(row["quantity"])),
                filled=Decimal(str(row["filled"])),
                price=_number(row["price"]),
                ordered_at_utc=datetime.fromisoformat(str(row["ordered_at_utc"])),
                is_open=bool(row["is_open"]),
                counted=_number(row["counted"]),
                counted_price=_number(row["counted_price"]),
            )
            for row in rows
        ]

    # -- The account

    async def look(self, symbol: Symbol) -> AccountLook | None:
        rows = await self._store.fetch_all(
            "SELECT * FROM account_looks WHERE mode = ? AND stock = ?",
            (self._mode, stock_key(symbol)),
        )
        if not rows:
            return None
        row = rows[0]
        return AccountLook(
            at_utc=datetime.fromisoformat(str(row["at_utc"])),
            held=Decimal(str(row["held"])),
            avg_cost=_number(row["avg_cost"]),
            explained=bool(row["explained"]),
            odd_since_utc=_time(row["odd_since_utc"]),
            odd_listed=str(row["odd_listed"]),
            odd_seen=bool(row["odd_seen"]),
        )

    async def save_look(
        self, symbol: Symbol, look: AccountLook, *, listed: Sequence[ListedOrder] = (),
        event: ShareEvent | None = None, instead_of: AccountLook | None = None,
    ) -> bool:  # fmt: skip
        """Replace the look that was read before, with the fills it counts and what it proved.

        False when another run stored one in between. Its look stands.
        """
        stock = stock_key(symbol)
        async with self._store.transaction() as conn:
            async with conn.execute(
                "SELECT at_utc FROM account_looks WHERE mode = ? AND stock = ?", (self._mode, stock)
            ) as cur:
                row = await cur.fetchone()
            stored = datetime.fromisoformat(str(row["at_utc"])) if row is not None else None
            if stored != (instead_of.at_utc if instead_of is not None else None):
                return False
            await conn.execute(
                """
                INSERT OR REPLACE INTO account_looks (
                    mode, stock, at_utc, held, avg_cost, explained, odd_since_utc, odd_listed, odd_seen
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self._mode, stock, look.at_utc.astimezone(UTC).isoformat(), str(look.held),
                    str(look.avg_cost) if look.avg_cost is not None else None, int(look.explained),
                    look.odd_since_utc.astimezone(UTC).isoformat() if look.odd_since_utc else None,
                    look.odd_listed, int(look.odd_seen),
                ),
            )  # fmt: skip
            if look.odd_since_utc is None:
                await conn.executemany(
                    """
                    UPDATE broker_orders SET counted = ?, counted_price = ?
                    WHERE mode = ? AND stock = ? AND number = ? AND side = ? AND ordered_at_utc = ?
                    """,
                    [
                        (
                            str(row.filled), str(row.price) if row.price is not None else None,
                            self._mode, stock, row.number, row.side.value,
                            row.ordered_at_utc.isoformat(),
                        )
                        for row in listed
                        if row.counted != row.filled
                    ],
                )  # fmt: skip
            if event is not None:
                await self._insert_event(conn, stock, event)
        return True

    # -- What changed the count without an order

    async def _insert_event(self, conn: aiosqlite.Connection, stock: str, event: ShareEvent) -> None:
        await conn.execute(
            """
            INSERT INTO share_events (mode, stock, at_utc, kind, amount, strategy_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                self._mode, stock, event.at_utc.astimezone(UTC).isoformat(), event.kind.value,
                str(event.amount), event.strategy_id,
            ),
        )  # fmt: skip

    async def add_event(self, symbol: Symbol, event: ShareEvent) -> None:
        async with self._store.transaction() as conn:
            await self._insert_event(conn, stock_key(symbol), event)

    async def events(self, symbol: Symbol) -> list[ShareEvent]:
        rows = await self._store.fetch_all(
            "SELECT * FROM share_events WHERE mode = ? AND stock = ? ORDER BY at_utc, id",
            (self._mode, stock_key(symbol)),
        )
        return [
            ShareEvent(
                at_utc=datetime.fromisoformat(str(row["at_utc"])),
                kind=ShareEventKind(str(row["kind"])),
                amount=Decimal(str(row["amount"])),
                strategy_id=str(row["strategy_id"]),
            )
            for row in rows
        ]

    # -- What the owner sees

    async def save_status(self, status: ShareStatus) -> None:
        """`told_reason` stays, so that the owner hears about each reason once."""
        await self._store.execute_autocommit(
            """
            INSERT INTO share_status (
                mode, strategy_id, symbol, bought, guarded, avg_cost, reason, updated_at_utc, state
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (mode, strategy_id, symbol) DO UPDATE SET
                bought = excluded.bought, guarded = excluded.guarded, avg_cost = excluded.avg_cost,
                reason = excluded.reason, updated_at_utc = excluded.updated_at_utc, state = excluded.state
            """,
            (
                self._mode, status.strategy_id, status.symbol, str(status.bought),
                str(status.guarded), str(status.avg_cost) if status.avg_cost is not None else None,
                status.reason, status.updated_at_utc.astimezone(UTC).isoformat(), status.state,
            ),
        )  # fmt: skip

    async def statuses(self, strategy_id: str | None = None) -> list[ShareStatus]:
        rows = await self._store.fetch_all(
            """
            SELECT * FROM share_status
            WHERE mode = ? AND (? IS NULL OR strategy_id = ?) AND CAST(bought AS REAL) > 0
              AND strategy_id IN (SELECT id FROM workflows)
            ORDER BY strategy_id, symbol
            """,
            (self._mode, strategy_id, strategy_id),
        )
        return [
            ShareStatus(
                strategy_id=str(row["strategy_id"]),
                symbol=str(row["symbol"]),
                bought=Decimal(str(row["bought"])),
                guarded=Decimal(str(row["guarded"])),
                reason=str(row["reason"]),
                updated_at_utc=datetime.fromisoformat(str(row["updated_at_utc"])),
                told_reason=str(row["told_reason"]),
                avg_cost=_number(row["avg_cost"]),
                state=str(row["state"]),
            )
            for row in rows
        ]

    async def forget_status(self, strategy_id: str) -> None:
        """For a strategy that sells the whole position. Then no share is left out."""
        await self._store.execute_autocommit(
            "DELETE FROM share_status WHERE mode = ? AND strategy_id = ?", (self._mode, strategy_id)
        )

    async def mark_told(self, status: ShareStatus) -> None:
        await self._store.execute_autocommit(
            "UPDATE share_status SET told_reason = ? WHERE mode = ? AND strategy_id = ? AND symbol = ?",
            (status.reason, self._mode, status.strategy_id, status.symbol),
        )
