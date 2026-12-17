"""Korea Investment & Securities (KIS Developers) BrokerAdapter for KR & US equities."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx

from app.brokers.base import register_broker
from app.brokers.kis.auth import KISTokenManager
from app.brokers.kis.rate_limit import AsyncTokenBucket
from app.brokers.kis.schemas import (
    KisDomesticBalanceResponse,
    KisDomesticQuoteResponse,
    KisEnvelope,
    KisOrderResponse,
    KisOverseasBalanceResponse,
    KisOverseasQuoteResponse,
)
from app.brokers.kis.symbols import (
    from_kis_overseas_exchange,
    get_balance_tr_id,
    get_cancel_tr_id,
    get_order_tr_id,
    to_kis_order_exchange,
    to_kis_quote_exchange,
)
from app.db.store import StateStore
from app.domain.errors import (
    BrokerAuthError,
    BrokerRateLimitError,
    BrokerRejectedError,
    BrokerUnavailableError,
    LiveTradingDisabledError,
)
from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    Balance,
    BrokerOrderAck,
    Currency,
    Exchange,
    LimitOrderSpec,
    OrderStatus,
    Position,
    Quote,
    Symbol,
    TradingMode,
)

KIS_PAPER_BASE_URL = "https://openapivts.koreainvestment.com:29443"
KIS_LIVE_BASE_URL = "https://openapi.koreainvestment.com:9443"

KIS_ERR_TOKEN_EXPIRED = "EGW00123"
KIS_ERR_RATE_LIMIT = "EGW00201"
KIS_ERR_RATE_LIMIT_CODES = frozenset({"EGW00201", "EGW00215"})


@dataclass(frozen=True)
class KISCredentials:
    """Mode-scoped KIS credentials (never shared across paper and live)."""

    app_key: str
    app_secret: str
    account_no: str
    account_product_code: str = "01"


@register_broker("kis")
class KISAdapter:
    """Production-safe KIS REST adapter with token cache, rate limiting, and KR/US mapping."""

    def __init__(
        self,
        *,
        mode: TradingMode,
        credentials: KISCredentials,
        store: StateStore,
        live_trading_enabled: bool = False,
        http_client: httpx.AsyncClient | None = None,
        rate_limit_tps: float | None = None,
        backoff_base_seconds: float = 0.6,
        account_cache_ttl_seconds: float = 5.0,
    ) -> None:
        if mode not in {TradingMode.PAPER, TradingMode.LIVE}:
            raise ValueError(f"KISAdapter requires PAPER or LIVE mode, got {mode!r}")
        if mode == TradingMode.LIVE and not live_trading_enabled:
            raise LiveTradingDisabledError(
                "Refusing to initialize LIVE KISAdapter without live_trading_enabled=True."
            )
        if not credentials.app_key or not credentials.app_secret or not credentials.account_no:
            raise BrokerAuthError("KIS credentials (app_key, app_secret, account_no) are required.")

        self._mode = mode
        self._creds = credentials
        self._base_url = KIS_PAPER_BASE_URL if mode == TradingMode.PAPER else KIS_LIVE_BASE_URL
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=10.0)
        self._tokens = KISTokenManager(
            mode=mode,
            base_url=self._base_url,
            app_key=credentials.app_key,
            app_secret=credentials.app_secret,
            store=store,
            client=self._client,
        )
        # KIS paper servers enforce a strict rolling window (~0.8 TPS safe steady rate)
        default_tps = 0.8 if mode == TradingMode.PAPER else 18.0
        self._limiter = AsyncTokenBucket(tps=rate_limit_tps or default_tps)
        self._backoff_base = backoff_base_seconds
        self._account_cache_ttl = max(0.0, account_cache_ttl_seconds)
        self._account_cache: tuple[float, AccountSnapshot] | None = None
        self._account_lock = asyncio.Lock()

    @property
    def name(self) -> str:
        return "kis"

    @property
    def mode(self) -> TradingMode:
        return self._mode

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def get_quote(self, symbol: Symbol) -> Quote:
        now = datetime.now(UTC)
        if symbol.exchange.is_domestic_kr:
            raw = await self._request(
                "GET",
                "/uapi/domestic-stock/v1/quotations/inquire-price",
                tr_id="FHKST01010100",
                params={
                    "FID_COND_MRKT_DIV_CODE": to_kis_quote_exchange(symbol.exchange),
                    "FID_INPUT_ISCD": symbol.ticker,
                },
                idempotent=True,
            )
            parsed = KisDomesticQuoteResponse.model_validate(raw)
            if parsed.output is None:
                raise BrokerRejectedError("KIS domestic quote response missing output payload.")
            return Quote(
                symbol=symbol,
                last_price=parsed.output.stck_prpr,
                currency=Currency.KRW,
                volume=parsed.output.acml_vol,
                as_of_utc=now,
            )

        raw = await self._request(
            "GET",
            "/uapi/overseas-price/v1/quotations/price",
            tr_id="HHDFS00000300",
            params={
                "AUTH": "",
                "EXCD": to_kis_quote_exchange(symbol.exchange),
                "SYMB": symbol.ticker,
            },
            idempotent=True,
        )
        parsed_us = KisOverseasQuoteResponse.model_validate(raw)
        if parsed_us.output is None:
            raise BrokerRejectedError("KIS overseas quote response missing output payload.")
        return Quote(
            symbol=symbol,
            last_price=parsed_us.output.last,
            currency=Currency.USD,
            volume=parsed_us.output.tvol,
            as_of_utc=now,
        )

    async def get_account_snapshot(self) -> AccountSnapshot:
        async with self._account_lock:
            if self._account_cache_ttl > 0 and self._account_cache is not None:
                cached_at, snapshot = self._account_cache
                if time.monotonic() - cached_at < self._account_cache_ttl:
                    return snapshot
            snapshot = await self._fetch_account_snapshot()
            if self._account_cache_ttl > 0:
                self._account_cache = (time.monotonic(), snapshot)
            return snapshot

    async def _fetch_account_snapshot(self) -> AccountSnapshot:
        now = datetime.now(UTC)
        kr_raw = await self._request(
            "GET",
            "/uapi/domestic-stock/v1/trading/inquire-balance",
            tr_id=get_balance_tr_id(self._mode, overseas=False),
            params={
                "CANO": self._creds.account_no,
                "ACNT_PRDT_CD": self._creds.account_product_code,
                "AFHR_FLPR_YN": "N",
                "OFL_YN": "",
                "INQR_DVSN": "02",
                "UNPR_DVSN": "01",
                "FUND_STTL_ICLD_YN": "N",
                "FNCG_AMT_AUTO_RDPT_YN": "N",
                "PRCS_DVSN": "01",
                "CTX_AREA_FK100": "",
                "CTX_AREA_NK100": "",
            },
            idempotent=True,
        )
        kr_parsed = KisDomesticBalanceResponse.model_validate(kr_raw)

        us_raw = await self._request(
            "GET",
            "/uapi/overseas-stock/v1/trading/inquire-balance",
            tr_id=get_balance_tr_id(self._mode, overseas=True),
            params={
                "CANO": self._creds.account_no,
                "ACNT_PRDT_CD": self._creds.account_product_code,
                "OVRS_EXCG_CD": "NASD",
                "TR_CRCY_CD": "USD",
                "CTX_AREA_FK200": "",
                "CTX_AREA_NK200": "",
            },
            idempotent=True,
        )
        us_parsed = KisOverseasBalanceResponse.model_validate(us_raw)

        balances: dict[Currency, Balance] = {}
        if kr_parsed.output2:
            s_kr = kr_parsed.output2[0]
            balances[Currency.KRW] = Balance(
                currency=Currency.KRW,
                cash_available=max(Decimal("0"), s_kr.dnca_tot_amt),
                total_equity=max(Decimal("0"), s_kr.tot_evlu_amt),
                peak_equity=max(Decimal("0"), s_kr.tot_evlu_amt),
                as_of_utc=now,
            )

        positions: list[Position] = []
        for item in kr_parsed.output1:
            if item.hldg_qty > Decimal("0"):
                positions.append(
                    Position(
                        symbol=Symbol(exchange=Exchange.KRX, ticker=item.pdno),
                        quantity=item.hldg_qty,
                        avg_cost=item.pchs_avg_pric,
                        last_price=item.prpr,
                        currency=Currency.KRW,
                    )
                )

        us_positions_value = Decimal("0")
        for us_item in us_parsed.output1:
            if us_item.ovrs_cblc_qty > Decimal("0"):
                pos = Position(
                    symbol=Symbol(
                        exchange=from_kis_overseas_exchange(us_item.ovrs_excg_cd),
                        ticker=us_item.ovrs_pdno,
                    ),
                    quantity=us_item.ovrs_cblc_qty,
                    avg_cost=us_item.pchs_avg_pric,
                    last_price=us_item.now_pric2,
                    currency=Currency.USD,
                )
                us_positions_value += pos.market_value
                positions.append(pos)

        if us_parsed.output2 is not None:
            us_cash = max(Decimal("0"), us_parsed.output2.frcr_dncl_amt_2)
            us_equity = us_cash + us_positions_value
            balances[Currency.USD] = Balance(
                currency=Currency.USD,
                cash_available=us_cash,
                total_equity=us_equity,
                peak_equity=us_equity,
                as_of_utc=now,
            )

        return AccountSnapshot(balances=balances, positions=tuple(positions))

    async def submit_order(self, order: ApprovedOrder) -> BrokerOrderAck:
        self._account_cache = None
        intent = order.intent
        tr_id = get_order_tr_id(self._mode, intent.symbol.exchange, intent.side)

        if intent.symbol.exchange.is_domestic_kr:
            if isinstance(intent.spec, LimitOrderSpec):
                ord_dvsn = "00"
                ord_unpr = str(intent.spec.limit_price.quantize(Decimal("1")))
            else:
                ord_dvsn = "01"
                ord_unpr = "0"

            raw = await self._request(
                "POST",
                "/uapi/domestic-stock/v1/trading/order-cash",
                tr_id=tr_id,
                json_body={
                    "CANO": self._creds.account_no,
                    "ACNT_PRDT_CD": self._creds.account_product_code,
                    "PDNO": intent.symbol.ticker,
                    "ORD_DVSN": ord_dvsn,
                    "ORD_QTY": str(int(intent.quantity)),
                    "ORD_UNPR": ord_unpr,
                },
                idempotent=False,
            )
        else:
            if not isinstance(intent.spec, LimitOrderSpec):
                raise BrokerRejectedError(
                    "KIS US equity API requires LimitOrderSpec (market orders unsupported)."
                )
            raw = await self._request(
                "POST",
                "/uapi/overseas-stock/v1/trading/order",
                tr_id=tr_id,
                json_body={
                    "CANO": self._creds.account_no,
                    "ACNT_PRDT_CD": self._creds.account_product_code,
                    "OVRS_EXCG_CD": to_kis_order_exchange(intent.symbol.exchange),
                    "PDNO": intent.symbol.ticker,
                    "ORD_QTY": str(int(intent.quantity)),
                    "OVRS_ORD_UNPR": str(intent.spec.limit_price),
                    "ORD_SVR_DVSN_CD": "0",
                    "ORD_DVSN": "00",
                },
                idempotent=False,
            )

        parsed = KisOrderResponse.model_validate(raw)
        if parsed.output is None:
            raise BrokerRejectedError("KIS order response missing ODNO.")
        self._account_cache = None
        return BrokerOrderAck(
            broker_order_id=parsed.output.ODNO,
            status=OrderStatus.SUBMITTED,
            message=parsed.msg1,
            submitted_at_utc=datetime.now(UTC),
        )

    async def cancel_order(self, symbol: Symbol, broker_order_id: str) -> BrokerOrderAck:
        self._account_cache = None
        tr_id = get_cancel_tr_id(self._mode, symbol.exchange)
        if symbol.exchange.is_domestic_kr:
            raw = await self._request(
                "POST",
                "/uapi/domestic-stock/v1/trading/order-rvsecncl",
                tr_id=tr_id,
                json_body={
                    "CANO": self._creds.account_no,
                    "ACNT_PRDT_CD": self._creds.account_product_code,
                    "KRX_FWDG_ORD_ORGNO": "",
                    "ORGN_ODNO": broker_order_id,
                    "ORD_DVSN": "00",
                    "RVSE_CNCL_DVSN_CD": "02",
                    "ORD_QTY": "0",
                    "ORD_UNPR": "0",
                    "QTY_ALL_ORD_YN": "Y",
                },
                idempotent=False,
            )
        else:
            raw = await self._request(
                "POST",
                "/uapi/overseas-stock/v1/trading/order-rvsecncl",
                tr_id=tr_id,
                json_body={
                    "CANO": self._creds.account_no,
                    "ACNT_PRDT_CD": self._creds.account_product_code,
                    "OVRS_EXCG_CD": to_kis_order_exchange(symbol.exchange),
                    "PDNO": symbol.ticker,
                    "ORGN_ODNO": broker_order_id,
                    "RVSE_CNCL_DVSN_CD": "02",
                    "ORD_QTY": "0",
                    "OVRS_ORD_UNPR": "0",
                },
                idempotent=False,
            )

        parsed = KisOrderResponse.model_validate(raw)
        self._account_cache = None
        return BrokerOrderAck(
            broker_order_id=parsed.output.ODNO if parsed.output else broker_order_id,
            status=OrderStatus.CANCELLED,
            message=parsed.msg1,
            submitted_at_utc=datetime.now(UTC),
        )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        tr_id: str,
        params: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
        idempotent: bool,
    ) -> dict[str, Any]:
        max_attempts = 3 if idempotent else 1
        refreshed_once = False

        for attempt in range(max_attempts):
            await self._limiter.acquire()
            token = await self._tokens.get_token()
            headers = {
                "content-type": "application/json; charset=utf-8",
                "authorization": f"Bearer {token}",
                "appkey": self._creds.app_key,
                "appsecret": self._creds.app_secret,
                "tr_id": tr_id,
                "custtype": "P",
            }
            url = f"{self._base_url}{path}"
            try:
                resp = await self._client.request(
                    method, url, headers=headers, params=params, json=json_body
                )
            except httpx.HTTPError as exc:
                if idempotent and attempt + 1 < max_attempts:
                    await asyncio.sleep(self._backoff_base * (2**attempt))
                    continue
                raise BrokerUnavailableError(
                    f"KIS transport error on {method} {path}: {exc.__class__.__name__}"
                ) from exc

            try:
                raw_json: Any = resp.json()
            except ValueError:
                raw_json = None

            raw_dict: dict[str, Any] | None = (
                raw_json if isinstance(raw_json, dict) else None
            )
            env: KisEnvelope | None = None
            if raw_dict is not None and "rt_cd" in raw_dict:
                env = KisEnvelope.model_validate(raw_dict)

            # KIS returns EGW00201 (rate limit) and EGW00123 (token expired) inside HTTP 500 JSON.
            if env is not None and raw_dict is not None:
                if resp.status_code < 400 and env.rt_cd == "0":
                    return raw_dict

                if env.msg_cd == KIS_ERR_TOKEN_EXPIRED and idempotent and not refreshed_once:
                    refreshed_once = True
                    await self._tokens.get_token(force_refresh=True)
                    continue

                if env.msg_cd in KIS_ERR_RATE_LIMIT_CODES:
                    if idempotent and attempt + 1 < max_attempts:
                        await asyncio.sleep(self._backoff_base * (2**attempt))
                        continue
                    raise BrokerRateLimitError(
                        f"KIS rate limit exceeded ({env.msg_cd}): {env.msg1}"
                    )

                if env.msg_cd == KIS_ERR_TOKEN_EXPIRED:
                    raise BrokerAuthError(f"KIS token expired ({env.msg_cd}): {env.msg1}")

                if resp.status_code >= 500:
                    raise BrokerUnavailableError(
                        f"KIS server error HTTP {resp.status_code} ({env.msg_cd}): {env.msg1}"
                    )
                raise BrokerRejectedError(f"KIS rejected {path} ({env.msg_cd}): {env.msg1}")

            if resp.status_code >= 500:
                raise BrokerUnavailableError(f"KIS server error HTTP {resp.status_code} on {path}")

            raise BrokerRejectedError(f"KIS unexpected HTTP {resp.status_code} response on {path}")

        raise BrokerRateLimitError(f"KIS request exhausted retries on {path}")
