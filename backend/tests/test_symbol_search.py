"""Deterministic and AI-assisted natural-language symbol search tests."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import respx

from app.config import Settings
from app.db.store import StateStore
from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    Balance,
    BrokerOrderAck,
    Currency,
    Exchange,
    OrderStatus,
    Quote,
    Symbol,
    TradingMode,
)
from app.main import create_app
from app.market.symbols import (
    SymbolSearchItem,
    extract_chosung,
    is_chosung_query,
    parse_ai_symbol_candidates,
    search_symbol_catalog,
)
from app.workflow.llm import LLMDecision, OpenAICompatibleLLMClient
from app.workflow.models import SignalDirection


def test_korean_chosung_and_thematic_catalog_search() -> None:
    assert extract_chosung("삼성전자") == "ㅅㅅㅈㅈ"
    assert is_chosung_query("ㅅㅅㅈㅈ") is True
    assert is_chosung_query("삼성") is False

    chosung_hits = search_symbol_catalog("ㅅㅅㅈㅈ")
    assert chosung_hits[0].symbol == Symbol(exchange=Exchange.KRX, ticker="005930")

    hynix_hits = search_symbol_catalog("ㅎㅇㄴㅅ")
    assert any(h.symbol.ticker == "000660" for h in hynix_hits)

    # Multi-token US theme excludes KRX domestic stocks
    us_ai = search_symbol_catalog("미국 AI 반도체", limit=10)
    assert any(h.symbol == Symbol(exchange=Exchange.NASDAQ, ticker="NVDA") for h in us_ai)
    assert all(h.symbol.exchange != Exchange.KRX for h in us_ai)

    # Product / nickname aliases
    buldak = search_symbol_catalog("불닭볶음면")
    assert buldak[0].symbol == Symbol(exchange=Exchange.KRX, ticker="003230")
    schd = search_symbol_catalog("슈드")
    assert schd[0].symbol == Symbol(exchange=Exchange.AMEX, ticker="SCHD")

    # Empty query yields popular curated stocks
    popular = search_symbol_catalog("", limit=5)
    assert len(popular) == 5
    assert popular[0].symbol.ticker == "005930"


def test_parse_ai_symbol_candidates_rejects_invalid_exchanges_and_tickers() -> None:
    raw = """```json
    {
      "items": [
        {"exchange": "KRX", "ticker": "005930", "name_ko": "ignored", "reason": "국내 반도체 대장주"},
        {"exchange": "KRX", "ticker": "SAMSUNG", "name_ko": "잘못된코드"},
        {"exchange": "BINANCE", "ticker": "BTCUSDT", "name_ko": "암호화폐"},
        {"exchange": "NASDAQ", "ticker": "$$$BAD", "name_ko": "잘못된티커"},
        {"exchange": "NASDAQ", "ticker": "GOOGL", "name_ko": "구글", "reason": "유튜브 모회사"}
      ]
    }
    ```"""
    parsed = parse_ai_symbol_candidates(raw, limit=5)
    assert [p.symbol.canonical for p in parsed] == ["KRX:005930", "NASDAQ:GOOGL"]
    # Known catalog entries preserve canonical Korean names
    assert parsed[0].name_ko == "삼성전자"
    assert parsed[0].source == "ai"
    assert parsed[0].reason == "국내 반도체 대장주"
    assert parsed[1].name_ko == "알파벳 A (구글)"

    # Malformed JSON fails closed to empty list
    assert parse_ai_symbol_candidates("not json at all") == []
    assert parse_ai_symbol_candidates('{"items": "wrong"}') == []


class _MinimalBroker:
    name = "kis"
    mode = TradingMode.PAPER

    async def get_account_snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(
            mode=TradingMode.PAPER,
            as_of_utc=datetime(2026, 12, 18, 0, 0, tzinfo=UTC),
            balances={Currency.KRW: Balance(currency=Currency.KRW, cash=Decimal("10000000"), total_equity=Decimal("10000000"))},
            positions=(),
        )

    async def get_quote(self, symbol: Symbol) -> Quote:
        return Quote(
            symbol=symbol,
            currency=Currency.KRW if symbol.exchange == Exchange.KRX else Currency.USD,
            last_price=Decimal("100"),
            as_of_utc=datetime(2026, 12, 18, 0, 0, tzinfo=UTC),
        )

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        return BrokerOrderAck(
            broker_order_id="B-1",
            idempotency_key=order.idempotency_key,
            status=OrderStatus.SUBMITTED,
            submitted_at_utc=datetime(2026, 12, 18, 0, 0, tzinfo=UTC),
        )

    async def cancel_order(self, broker_order_id: str, symbol: Symbol) -> BrokerOrderAck:
        _ = symbol
        return BrokerOrderAck(
            broker_order_id=broker_order_id,
            idempotency_key="k",
            status=OrderStatus.CANCELLED,
            submitted_at_utc=datetime(2026, 12, 18, 0, 0, tzinfo=UTC),
        )

    async def close(self) -> None:
        return None


class _FakeSymbolLLM:
    async def evaluate_signal(
        self,
        *,
        symbol: Symbol,
        prompt: str,
        market_summary: dict[str, str],
        model: str | None = None,
    ) -> LLMDecision:
        _ = (symbol, prompt, market_summary, model)
        return LLMDecision(direction=SignalDirection.NEUTRAL, confidence=Decimal("0.5"), rationale="noop")

    async def list_models(self, *, refresh: bool = False) -> list[str]:
        _ = refresh
        return ["solar-pro4"]

    async def resolve_symbols(self, *, query: str, limit: int = 5) -> list[SymbolSearchItem]:
        _ = (query, limit)
        return [
            SymbolSearchItem(
                symbol=Symbol(exchange=Exchange.NASDAQ, ticker="GOOGL"),
                name_ko="알파벳 A (구글)",
                name_en="Alphabet Inc. Class A",
                sector_ko="빅테크 · 검색 · AI",
                source="ai",
                reason="유튜브 운영 모회사",
            )
        ]

    async def close(self) -> None:
        return None


async def test_symbol_search_http_endpoint_catalog_and_ai_fallback(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "sym_search.db")
    await store.open()
    try:
        cfg = Settings(
            _env_file=None,  # type: ignore[call-arg]
            database_path=tmp_path / "sym_search.db",
            trading_mode=TradingMode.PAPER,
            live_trading_enabled=False,
            llm_api_base_url="",
        )
        app = create_app(
            settings=cfg,
            store=store,
            broker=_MinimalBroker(),
            llm=_FakeSymbolLLM(),
            start_scheduler=False,
        )
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                r1 = await client.get("/api/v1/market/symbols/search?q=삼전&limit=5")
                assert r1.status_code == 200
                body1 = r1.json()
                assert body1["ai_used"] is False
                assert body1["items"][0]["symbol"] == {"exchange": "KRX", "ticker": "005930"}

                r2 = await client.get("/api/v1/market/symbols/search?q=유튜브%20운영하는%20회사&use_ai=true")
                assert r2.status_code == 200
                body2 = r2.json()
                assert body2["ai_used"] is True
                assert body2["items"][0]["symbol"] == {"exchange": "NASDAQ", "ticker": "GOOGL"}
                assert body2["items"][0]["source"] == "ai"

                # Market & asset filters + pagination for infinite scroll
                r_kr = await client.get("/api/v1/market/symbols/search?market=kr&limit=15&offset=0")
                assert r_kr.status_code == 200
                kr_p1 = r_kr.json()
                assert kr_p1["total"] > 15
                assert kr_p1["has_more"] is True
                assert all(it["symbol"]["exchange"] == "KRX" for it in kr_p1["items"])

                r_kr2 = await client.get("/api/v1/market/symbols/search?market=kr&limit=15&offset=15")
                assert r_kr2.status_code == 200
                kr_p2 = r_kr2.json()
                p1_tickers = {it["symbol"]["ticker"] for it in kr_p1["items"]}
                p2_tickers = {it["symbol"]["ticker"] for it in kr_p2["items"]}
                assert p1_tickers.isdisjoint(p2_tickers)

                r_us_etf = await client.get("/api/v1/market/symbols/search?market=us&asset_type=etf&limit=20")
                assert r_us_etf.status_code == 200
                us_etf = r_us_etf.json()
                assert len(us_etf["items"]) > 0
                assert all(
                    it["symbol"]["exchange"] in ("NASDAQ", "NYSE", "AMEX")
                    and it["asset_type"] == "etf"
                    for it in us_etf["items"]
                )
    finally:
        await store.close()


async def test_openai_llm_resolve_symbols_fails_soft_on_http_error() -> None:
    with respx.mock:
        respx.post("https://litellm.example.test/v1/chat/completions").mock(
            return_value=httpx.Response(503, text="unavailable")
        )
        client = OpenAICompatibleLLMClient(
            base_url="https://litellm.example.test",
            api_key="sk-test",
            default_model="solar-pro4",
        )
        try:
            assert await client.resolve_symbols(query="유튜브 운영하는 회사") == []
        finally:
            await client.close()
