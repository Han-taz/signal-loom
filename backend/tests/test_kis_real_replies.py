"""The KIS parsers against replies recorded from the paper servers.

Field names and formats are as KIS sent them. Account values and order numbers are invented.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from app.brokers.kis.adapter import KISAdapter, KISCredentials
from app.db.store import StateStore
from app.domain.errors import BrokerRejectedError
from app.domain.models import OrderSide, OrderStatus, Symbol, TradingMode

FIXTURES = Path(__file__).parent / "fixtures" / "kis"
SAMSUNG = Symbol.parse("KRX:005930")
APPLE = Symbol.parse("NASDAQ:AAPL")


@asynccontextmanager
async def _adapter(tmp_path: Path, name: str) -> AsyncIterator[KISAdapter]:
    recorded = json.loads((FIXTURES / name).read_text(encoding="utf-8"))

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth2/tokenP":
            return httpx.Response(200, json={"access_token": "t", "expires_in": 86400})
        assert request.headers["tr_id"] == recorded["tr_id"]
        return httpx.Response(200, json=recorded["body"], headers={"tr_cont": recorded["tr_cont"]})

    store = StateStore(tmp_path / "kis.db")
    await store.open()
    try:
        yield KISAdapter(
            mode=TradingMode.PAPER,
            credentials=KISCredentials("k", "s", "50001234"),
            store=store,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(answer)),
            rate_limit_tps=1000.0,
        )
    finally:
        await store.close()


async def test_quotes(tmp_path: Path) -> None:
    async with _adapter(tmp_path, "kr_quote.json") as adapter:
        quote = await adapter.get_quote(SAMSUNG)
        assert (str(quote.last_price), quote.volume) == ("183900", 12222643)
    async with _adapter(tmp_path, "us_quote.json") as adapter:
        quote = await adapter.get_quote(APPLE)
        assert (str(quote.last_price), quote.volume) == ("345.6700", 12929927)


@pytest.mark.parametrize(
    ("name", "symbol"),
    [("kr_quote_unknown.json", "KRX:999999"), ("us_quote_unknown.json", "NASDAQ:KO")],
)
async def test_a_symbol_kis_does_not_know_is_a_broker_error(
    tmp_path: Path, name: str, symbol: str
) -> None:
    """KIS answers "success" with a price of 0 (KR) or blank fields (US)."""
    async with _adapter(tmp_path, name) as adapter:
        with pytest.raises(BrokerRejectedError, match="no price for"):
            await adapter.get_quote(Symbol.parse(symbol))


async def test_daily_bars(tmp_path: Path) -> None:
    now = datetime(2026, 12, 25, 10, tzinfo=UTC)
    async with _adapter(tmp_path, "kr_daily_bars.json") as adapter:
        bars = await adapter.get_daily_bars(SAMSUNG, limit=3, end_date_utc=now)
        last = bars[-1]
        assert last.timestamp_utc == datetime(2026, 12, 24, 6, 30, tzinfo=UTC)
        assert [str(v) for v in (last.open, last.high, last.low, last.close)] == [
            "184100", "185000", "181600", "183900",
        ]  # fmt: skip
        assert last.volume == 12222643
    async with _adapter(tmp_path, "us_daily_bars.json") as adapter:
        bars = await adapter.get_daily_bars(APPLE, limit=3, end_date_utc=now)
        assert bars[-1].timestamp_utc == datetime(2026, 12, 24, 21, 0, tzinfo=UTC)
        assert str(bars[-1].close) == "345.6700"


@pytest.mark.parametrize(
    ("name", "symbol"),
    [
        ("kr_daily_bars_before_listing.json", "KRX:373220"),
        ("us_daily_bars_before_listing.json", "NASDAQ:ABNB"),
    ],
)
async def test_the_backfill_sees_no_bars_before_a_listing(
    tmp_path: Path, name: str, symbol: str
) -> None:
    async with _adapter(tmp_path, name) as adapter:
        end = datetime(2020, 12, 1, tzinfo=UTC)
        assert await adapter.get_daily_bars(Symbol.parse(symbol), limit=95, end_date_utc=end) == ()


async def test_kr_order_list(tmp_path: Path) -> None:
    async with _adapter(tmp_path, "kr_orders.json") as adapter:
        buy, sell, cancel, cancelled = await adapter.list_order_fills(
            start_date_utc=datetime(2026, 7, 1, tzinfo=UTC),
            end_date_utc=datetime(2026, 7, 2, tzinfo=UTC),
            require_complete=True,
        )
    assert (buy.side, buy.status, str(buy.avg_fill_price)) == (OrderSide.BUY, OrderStatus.FILLED, "200000")
    # A market order carries a price of 0, which is no limit price.
    assert buy.limit_price is None and buy.ordered_at_utc == datetime(2026, 7, 2, 1, 5, 1, tzinfo=UTC)
    assert (sell.side, sell.status) == (OrderSide.SELL, OrderStatus.FILLED)
    assert cancel.is_amendment and cancel.avg_fill_price is None
    assert not cancelled.is_amendment and cancelled.status is OrderStatus.CANCELLED
    assert str(cancelled.limit_price) == "150000" and cancelled.filled_qty == 0


async def test_us_order_list_without_orders(tmp_path: Path) -> None:
    async with _adapter(tmp_path, "us_orders_empty.json") as adapter:
        now = datetime(2026, 12, 25, tzinfo=UTC)
        found = await adapter.list_order_fills(
            start_date_utc=now, end_date_utc=now, overseas=True, require_complete=True
        )
    assert found == ()
