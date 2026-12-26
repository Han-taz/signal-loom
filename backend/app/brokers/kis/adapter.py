"""Korea Investment & Securities (KIS Developers) BrokerAdapter for KR & US equities."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from datetime import time as dt_time
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.brokers.base import register_broker
from app.brokers.kis.auth import KISTokenManager
from app.brokers.kis.closing_prices import ClosingPrices
from app.brokers.kis.rate_limit import AsyncTokenBucket
from app.brokers.kis.schemas import (
    KisDomesticBalanceResponse,
    KisDomesticDailyChartResponse,
    KisDomesticFillsResponse,
    KisDomesticQuoteResponse,
    KisDomesticSummaryItem,
    KisEnvelope,
    KisOrderResponse,
    KisOverseasBalanceResponse,
    KisOverseasDailyChartResponse,
    KisOverseasFillsResponse,
    KisOverseasOrderCapacityResponse,
    KisOverseasQuoteResponse,
)
from app.brokers.kis.symbols import (
    from_kis_overseas_exchange,
    get_balance_tr_id,
    get_cancel_tr_id,
    get_order_capacity_tr_id,
    get_order_fills_tr_id,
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
    KillSwitchActiveError,
    LiveTradingDisabledError,
    OrderListTooLongError,
)
from app.domain.models import (
    AccountSnapshot,
    ApprovedOrder,
    Balance,
    BrokerOrderAck,
    BrokerOrderFill,
    Currency,
    Exchange,
    LimitOrderSpec,
    OrderSide,
    OrderStatus,
    Position,
    Quote,
    Symbol,
    TradingMode,
)
from app.engine.market_hours import session_close_utc
from app.workflow.models import OHLCVBar

KIS_PAPER_BASE_URL = "https://openapivts.koreainvestment.com:29443"
KIS_LIVE_BASE_URL = "https://openapi.koreainvestment.com:9443"

KIS_ERR_TOKEN_EXPIRED = "EGW00123"
KIS_ERR_RATE_LIMIT = "EGW00201"
KIS_ERR_RATE_LIMIT_CODES = frozenset({"EGW00201", "EGW00215"})

logger = logging.getLogger(__name__)

_KR_TZ = ZoneInfo("Asia/Seoul")
_US_TZ = ZoneInfo("America/New_York")
_MAX_DAILY_BAR_PAGES = 5
_REQUEST_SECONDS = 15.0


def _parse_yyyymmdd(raw: str) -> date | None:
    cleaned = raw.strip()
    if len(cleaned) != 8 or not cleaned.isdigit():
        return None
    try:
        return date(int(cleaned[0:4]), int(cleaned[4:6]), int(cleaned[6:8]))
    except ValueError:
        return None


def _parse_positive_decimal(raw: str) -> Decimal | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    return value if value > 0 else None


def _parse_nonneg_decimal(raw: str) -> Decimal:
    cleaned = raw.strip()
    if not cleaned:
        return Decimal("0")
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return Decimal("0")
    return value if value > 0 else Decimal("0")


def _parse_order_time_utc(kst_date: str, kst_time: str) -> datetime | None:
    day, clock = _parse_yyyymmdd(kst_date), kst_time.strip()
    if day is None or len(clock) != 6 or not clock.isdigit():
        return None
    try:
        local = dt_time(int(clock[:2]), int(clock[2:4]), int(clock[4:]))
    except ValueError:
        return None
    return datetime.combine(day, local, tzinfo=_KR_TZ).astimezone(UTC)


def _is_amendment(odno: str, original_odno: str) -> bool:
    """True for a cancel or revision row, which carries the number of the order it changes."""
    original = original_odno.strip().lstrip("0")
    return original not in ("", odno.lstrip("0"))


def _require_usable_fill_row(*fields: str, side_code: str) -> None:
    if not all(field.strip() for field in fields) or side_code.strip() not in ("01", "02"):
        raise BrokerUnavailableError("KIS order list has a row that cannot be identified.")


def _parse_nonneg_int(raw: str) -> int:
    cleaned = raw.strip()
    if not cleaned:
        return 0
    try:
        return max(0, int(Decimal(cleaned)))
    except (InvalidOperation, ValueError):
        return 0


def _build_bar(
    symbol: Symbol,
    trading_day: date,
    open_raw: str,
    high_raw: str,
    low_raw: str,
    close_raw: str,
    vol_raw: str,
    *,
    max_timestamp_utc: datetime | None = None,
) -> OHLCVBar | None:
    close_p = _parse_positive_decimal(close_raw)
    if close_p is None:
        return None
    open_p = _parse_positive_decimal(open_raw) or close_p
    high_p = _parse_positive_decimal(high_raw) or max(open_p, close_p)
    low_p = _parse_positive_decimal(low_raw) or min(open_p, close_p)
    high_p = max(high_p, open_p, close_p)
    low_p = min(low_p, open_p, close_p)
    bar_ts = session_close_utc(symbol.exchange, trading_day)
    if max_timestamp_utc is not None and bar_ts > max_timestamp_utc:
        bar_ts = max_timestamp_utc
    return OHLCVBar(
        symbol=symbol,
        timestamp_utc=bar_ts,
        open=open_p,
        high=high_p,
        low=low_p,
        close=close_p,
        volume=_parse_nonneg_int(vol_raw),
    )


def _parse_decimal(raw: str) -> Decimal | None:
    try:
        value = Decimal(raw.strip())
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def _kr_cash_after_settlement(summary: KisDomesticSummaryItem) -> Decimal:
    """Cash left for new orders once every trade already made has settled.

    KIS states it (D+2) and its parts allow the same sum. The smaller of the two counts, so a
    stale or unfilled field cannot hide a purchase. With neither, no cash is assumed.
    """
    stated = _parse_decimal(summary.prvs_rcdl_excc_amt)
    parts = [
        _parse_decimal(raw)
        for raw in (
            summary.dnca_tot_amt,
            summary.bfdy_sll_amt,
            summary.thdt_sll_amt,
            summary.bfdy_buy_amt,
            summary.thdt_buy_amt,
            summary.bfdy_tlex_amt,
            summary.thdt_tlex_amt,
        )
    ]
    known = [part for part in parts if part is not None]
    readings = [] if stated is None else [stated]
    if len(known) == len(parts):
        deposit, sold_before, sold_today, *spent = known
        summed = deposit + sold_before + sold_today - sum(spent, Decimal("0"))
        # Users report paper accounts on which KIS leaves the stated amount at 0.
        readings = [summed] if not stated else [stated, summed]
    return max(Decimal("0"), min(readings, default=Decimal("0")))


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
        value_at_close: bool = False,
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
        self._store = store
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
        self._closing_prices = ClosingPrices(self.get_quote) if value_at_close else None
        self._last_tr_cont: str = ""

    @property
    def name(self) -> str:
        return "kis"

    @property
    def mode(self) -> TradingMode:
        return self._mode

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def invalidate_account_cache(self) -> None:
        """Clear cached account balances immediately after fill/cancel state transitions (P0-09)."""
        self._account_cache = None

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
            if parsed.output.stck_prpr <= 0:
                raise BrokerRejectedError(f"KIS has no price for {symbol.canonical}.")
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
        last_price = _parse_positive_decimal(parsed_us.output.last)
        if last_price is None:
            raise BrokerRejectedError(f"KIS has no price for {symbol.canonical}.")
        return Quote(
            symbol=symbol,
            last_price=last_price,
            currency=Currency.USD,
            volume=_parse_nonneg_int(parsed_us.output.tvol),
            as_of_utc=now,
        )

    async def get_daily_bars(
        self,
        symbol: Symbol,
        *,
        limit: int = 120,
        end_date_utc: datetime | None = None,
    ) -> tuple[OHLCVBar, ...]:
        """Fetch up to `limit` (1-365) adjusted daily bars ending at end_date_utc, oldest first.

        BarHistoryService pages with this method to build longer histories.
        """
        if not 1 <= limit <= 365:
            raise ValueError(f"KIS daily bar limit must be between 1 and 365, got {limit}.")
        anchor_utc = (end_date_utc or datetime.now(UTC)).astimezone(UTC)
        local_tz = _KR_TZ if symbol.exchange.is_domestic_kr else _US_TZ
        cursor_end = anchor_utc.astimezone(local_tz).date()
        bars_by_date: dict[date, OHLCVBar] = {}

        for page in range(_MAX_DAILY_BAR_PAGES):
            if len(bars_by_date) >= limit:
                break

            page_dates: list[date] = []
            if symbol.exchange.is_domestic_kr:
                window_start = cursor_end - timedelta(days=150)
                raw = await self._request(
                    "GET",
                    "/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice",
                    tr_id="FHKST03010100",
                    params={
                        "FID_COND_MRKT_DIV_CODE": to_kis_quote_exchange(symbol.exchange),
                        "FID_INPUT_ISCD": symbol.ticker,
                        "FID_INPUT_DATE_1": window_start.strftime("%Y%m%d"),
                        "FID_INPUT_DATE_2": cursor_end.strftime("%Y%m%d"),
                        "FID_PERIOD_DIV_CODE": "D",
                        "FID_ORG_ADJ_PRC": "0",
                    },
                    idempotent=True,
                )
                parsed_kr = KisDomesticDailyChartResponse.model_validate(raw)
                for kr_item in parsed_kr.output2:
                    trading_day = _parse_yyyymmdd(kr_item.stck_bsop_date)
                    if trading_day is None or trading_day > cursor_end:
                        continue
                    bar = _build_bar(
                        symbol,
                        trading_day,
                        kr_item.stck_oprc,
                        kr_item.stck_hgpr,
                        kr_item.stck_lwpr,
                        kr_item.stck_clpr,
                        kr_item.acml_vol,
                        max_timestamp_utc=anchor_utc,
                    )
                    if bar is not None:
                        bars_by_date[trading_day] = bar
                        page_dates.append(trading_day)
            else:
                bymd = "" if (page == 0 and end_date_utc is None) else cursor_end.strftime("%Y%m%d")
                raw = await self._request(
                    "GET",
                    "/uapi/overseas-price/v1/quotations/dailyprice",
                    tr_id="HHDFS76240000",
                    params={
                        "AUTH": "",
                        "EXCD": to_kis_quote_exchange(symbol.exchange),
                        "SYMB": symbol.ticker,
                        "GUBN": "0",
                        "BYMD": bymd,
                        "MODP": "1",
                    },
                    idempotent=True,
                )
                parsed_us = KisOverseasDailyChartResponse.model_validate(raw)
                for us_item in parsed_us.output2:
                    trading_day = _parse_yyyymmdd(us_item.xymd)
                    if trading_day is None or trading_day > cursor_end:
                        continue
                    bar = _build_bar(
                        symbol,
                        trading_day,
                        us_item.open,
                        us_item.high,
                        us_item.low,
                        us_item.clos,
                        us_item.tvol,
                        max_timestamp_utc=anchor_utc,
                    )
                    if bar is not None:
                        bars_by_date[trading_day] = bar
                        page_dates.append(trading_day)

            if not page_dates:
                break
            oldest_in_page = min(page_dates)
            next_end = oldest_in_page - timedelta(days=1)
            if next_end >= cursor_end:
                break
            cursor_end = next_end

        ordered_dates = sorted(bars_by_date)[-limit:]
        return tuple(bars_by_date[d] for d in ordered_dates)

    async def get_account_snapshot(self) -> AccountSnapshot:
        async with self._account_lock:
            if self._account_cache_ttl > 0 and self._account_cache is not None:
                cached_at, snapshot = self._account_cache
                if time.monotonic() - cached_at < self._account_cache_ttl:
                    return snapshot
            snapshot = await self._fetch_account_snapshot()
            if self._closing_prices is not None:
                snapshot = await self._closing_prices.apply(snapshot)
            if self._account_cache_ttl > 0:
                self._account_cache = (time.monotonic(), snapshot)
            return snapshot

    async def _fetch_account_snapshot(self) -> AccountSnapshot:
        now = datetime.now(UTC)
        max_pages = 10

        # Paginate KR domestic balance across tr_cont M/F pages (P1-04)
        kr_items = []
        kr_summary = None
        kr_fk, kr_nk = "", ""
        for page in range(max_pages):
            self._last_tr_cont = ""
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
                    "CTX_AREA_FK100": kr_fk,
                    "CTX_AREA_NK100": kr_nk,
                },
                idempotent=True,
                tr_cont="N" if page > 0 else "",
            )
            kr_parsed = KisDomesticBalanceResponse.model_validate(kr_raw)
            kr_items.extend(kr_parsed.output1)
            if kr_summary is None and kr_parsed.output2:
                kr_summary = kr_parsed.output2[0]
            cont = self._last_tr_cont
            next_fk = str(kr_raw.get("ctx_area_fk100", "")).strip()
            next_nk = str(kr_raw.get("ctx_area_nk100", "")).strip()
            if cont not in ("M", "F") or (not next_fk and not next_nk) or (next_fk == kr_fk and next_nk == kr_nk):
                break
            kr_fk, kr_nk = next_fk, next_nk

        # Paginate US overseas balance across tr_cont M/F pages (P1-04)
        us_items = []
        us_fk, us_nk = "", ""
        for page in range(max_pages):
            self._last_tr_cont = ""
            us_raw = await self._request(
                "GET",
                "/uapi/overseas-stock/v1/trading/inquire-balance",
                tr_id=get_balance_tr_id(self._mode, overseas=True),
                params={
                    "CANO": self._creds.account_no,
                    "ACNT_PRDT_CD": self._creds.account_product_code,
                    "OVRS_EXCG_CD": "NASD",
                    "TR_CRCY_CD": "USD",
                    "CTX_AREA_FK200": us_fk,
                    "CTX_AREA_NK200": us_nk,
                },
                idempotent=True,
                tr_cont="N" if page > 0 else "",
            )
            us_parsed = KisOverseasBalanceResponse.model_validate(us_raw)
            us_items.extend(us_parsed.output1)
            cont = self._last_tr_cont
            next_fk = str(us_raw.get("ctx_area_fk200", "")).strip()
            next_nk = str(us_raw.get("ctx_area_nk200", "")).strip()
            if cont not in ("M", "F") or (not next_fk and not next_nk) or (next_fk == us_fk and next_nk == us_nk):
                break
            us_fk, us_nk = next_fk, next_nk

        balances: dict[Currency, Balance] = {}
        if kr_summary is not None:
            balances[Currency.KRW] = Balance(
                currency=Currency.KRW,
                cash_available=_kr_cash_after_settlement(kr_summary),
                total_equity=max(Decimal("0"), kr_summary.tot_evlu_amt),
                peak_equity=max(Decimal("0"), kr_summary.tot_evlu_amt),
                as_of_utc=now,
            )

        positions: list[Position] = []
        seen_positions: set[str] = set()
        for item in kr_items:
            if item.hldg_qty > Decimal("0"):
                sym = Symbol(exchange=Exchange.KRX, ticker=item.pdno)
                if sym.canonical in seen_positions:
                    continue
                seen_positions.add(sym.canonical)
                positions.append(
                    Position(
                        symbol=sym,
                        quantity=item.hldg_qty,
                        avg_cost=item.pchs_avg_pric,
                        last_price=item.prpr,
                        currency=Currency.KRW,
                        name=item.prdt_name.strip(),
                    )
                )

        us_positions_value = Decimal("0")
        for us_item in us_items:
            if us_item.ovrs_cblc_qty > Decimal("0"):
                sym = Symbol(
                    exchange=from_kis_overseas_exchange(us_item.ovrs_excg_cd),
                    ticker=us_item.ovrs_pdno,
                )
                if sym.canonical in seen_positions:
                    continue
                seen_positions.add(sym.canonical)
                pos = Position(
                    symbol=sym,
                    quantity=us_item.ovrs_cblc_qty,
                    avg_cost=us_item.pchs_avg_pric,
                    last_price=us_item.now_pric2,
                    currency=Currency.USD,
                    name=us_item.ovrs_item_name.strip(),
                )
                us_positions_value += pos.market_value
                positions.append(pos)

        us_cash = await self._fetch_usd_cash()
        if us_cash is not None:
            us_equity = us_cash + us_positions_value
            balances[Currency.USD] = Balance(
                currency=Currency.USD,
                cash_available=us_cash,
                total_equity=us_equity,
                peak_equity=us_equity,
                as_of_utc=now,
            )

        return AccountSnapshot(balances=balances, positions=tuple(positions))

    async def _fetch_usd_cash(self) -> Decimal | None:
        """Dollars free for a purchase, or None when KIS does not state them.

        The balance reply has no cash field, and a guess of 0 would look like a total loss.
        """
        try:
            raw = await self._request(
                "GET",
                "/uapi/overseas-stock/v1/trading/inquire-psamount",
                tr_id=get_order_capacity_tr_id(self._mode),
                params={
                    "CANO": self._creds.account_no,
                    "ACNT_PRDT_CD": self._creds.account_product_code,
                    "OVRS_EXCG_CD": "NASD",
                    # KIS needs a stock and a price. They change only the quantities in the reply.
                    "OVRS_ORD_UNPR": "1",
                    "ITEM_CD": "AAPL",
                },
                idempotent=True,
            )
        except BrokerRejectedError as exc:
            # For example an account without overseas trading. Its KR side must stay readable.
            logger.warning("No USD balance: %s", exc)
            return None
        capacity = KisOverseasOrderCapacityResponse.model_validate(raw).output
        if capacity is None or capacity.tr_crcy_cd != "USD":
            return None
        return max(Decimal("0"), capacity.ovrs_ord_psbl_amt)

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
                    # Paper accounts trade on KRX only, and NXT takes no market orders.
                    "EXCG_ID_DVSN_CD": "KRX",
                    "SLL_TYPE": "01" if intent.side is OrderSide.SELL else "",
                },
                idempotent=False,
                check_kill_switch=True,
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
                    "SLL_TYPE": "00" if intent.side is OrderSide.SELL else "",
                    "ORD_SVR_DVSN_CD": "0",
                    "ORD_DVSN": "00",
                },
                idempotent=False,
                check_kill_switch=True,
            )

        parsed = KisOrderResponse.model_validate(raw)
        if parsed.output is None or not parsed.output.ODNO:
            # HTTP 200 with rt_cd=0 but missing ODNO is ambiguous (may have been accepted); fail uncertain (P0-06)
            raise BrokerUnavailableError("KIS order response missing ODNO (uncertain submit).")
        self._account_cache = None
        return BrokerOrderAck(
            broker_order_id=parsed.output.ODNO,
            status=OrderStatus.SUBMITTED,
            message=parsed.msg1,
            branch=parsed.output.KRX_FWDG_ORD_ORGNO,
            submitted_at_utc=datetime.now(UTC),
        )

    async def cancel_order(self, symbol: Symbol, broker_order_id: str) -> BrokerOrderAck:
        self._account_cache = None
        tr_id = get_cancel_tr_id(self._mode, symbol.exchange)
        rest, branch = await self._store.order_to_cancel(
            symbol, broker_order_id, mode=self._mode
        ) or (Decimal("0"), "")
        if symbol.exchange.is_domestic_kr:
            raw = await self._request(
                "POST",
                "/uapi/domestic-stock/v1/trading/order-rvsecncl",
                tr_id=tr_id,
                json_body={
                    "CANO": self._creds.account_no,
                    "ACNT_PRDT_CD": self._creds.account_product_code,
                    "KRX_FWDG_ORD_ORGNO": branch,
                    "ORGN_ODNO": broker_order_id,
                    "ORD_DVSN": "00",
                    "RVSE_CNCL_DVSN_CD": "02",
                    "ORD_QTY": str(int(rest)),
                    "ORD_UNPR": "0",
                    "QTY_ALL_ORD_YN": "Y",
                    "EXCG_ID_DVSN_CD": "KRX",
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
                    "ORD_QTY": str(int(rest)),
                    "OVRS_ORD_UNPR": "0",
                    "MGCO_APTM_ODNO": "",
                    "ORD_SVR_DVSN_CD": "0",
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

    def lists_one_stock(self, *, overseas: bool) -> bool:
        """KIS documents the stock filter for all but the US list of paper accounts."""
        return not overseas or self._mode is TradingMode.LIVE

    async def list_order_fills(
        self,
        *,
        start_date_utc: datetime,
        end_date_utc: datetime,
        overseas: bool = False,
        require_complete: bool = False,
        symbol: Symbol | None = None,
    ) -> tuple[BrokerOrderFill, ...]:
        """Fetch normalized KR or US order execution/fill statuses for reconciliation."""
        if symbol is not None and not self.lists_one_stock(overseas=overseas):
            raise ValueError("KIS paper accounts list US orders of all stocks only.")
        truncated = "KIS order list is longer than the pages that could be read."
        now = datetime.now(UTC)
        tz = _US_TZ if overseas else _KR_TZ
        start_str = start_date_utc.astimezone(tz).strftime("%Y%m%d")
        end_str = end_date_utc.astimezone(tz).strftime("%Y%m%d")
        tr_id = get_order_fills_tr_id(self._mode, overseas=overseas)
        fills: list[BrokerOrderFill] = []

        # A caller can ask for fewer days, but not for less than one.
        max_pages = 10 if require_complete and start_str != end_str else 100
        if not overseas:
            kr_fk, kr_nk = "", ""
            seen_kr: set[tuple[str, ...]] = set()
            for page in range(max_pages):
                self._last_tr_cont = ""
                raw = await self._request(
                    "GET",
                    "/uapi/domestic-stock/v1/trading/inquire-daily-ccld",
                    tr_id=tr_id,
                    params={
                        "CANO": self._creds.account_no,
                        "ACNT_PRDT_CD": self._creds.account_product_code,
                        "INQR_STRT_DT": start_str,
                        "INQR_END_DT": end_str,
                        "SLL_BUY_DVSN_CD": "00",
                        "INQR_DVSN": "00",
                        "PDNO": symbol.ticker if symbol is not None else "",
                        "CCLD_DVSN": "00",
                        "ORD_GNO_BRNO": "",
                        "ODNO": "",
                        "INQR_DVSN_3": "00",
                        "INQR_DVSN_1": "",
                        "CTX_AREA_FK100": kr_fk,
                        "CTX_AREA_NK100": kr_nk,
                        "EXCG_ID_DVSN_CD": "ALL",
                    },
                    idempotent=True,
                    tr_cont="N" if page > 0 else "",
                )
                if require_complete and "output1" not in raw:
                    raise BrokerUnavailableError("KIS order list response has no order rows field.")
                parsed_kr = KisDomesticFillsResponse.model_validate(raw)
                for item in parsed_kr.output1:
                    if require_complete:
                        _require_usable_fill_row(
                            item.odno, item.pdno, side_code=item.sll_buy_dvsn_cd
                        )
                    odno = item.odno.strip()
                    ticker = item.pdno.strip()
                    # Order numbers are per branch, so a complete list keeps one number per instrument.
                    kr_key = (odno, ticker, item.sll_buy_dvsn_cd) if require_complete else (odno,)
                    if not odno or not ticker or kr_key in seen_kr:
                        continue
                    seen_kr.add(kr_key)
                    order_qty = _parse_nonneg_decimal(item.ord_qty)
                    filled_qty = _parse_nonneg_decimal(item.tot_ccld_qty)
                    remaining_qty = _parse_nonneg_decimal(item.rmn_qty)
                    avg_price = _parse_positive_decimal(item.avg_prvs)
                    cancelled_qty = _parse_nonneg_decimal(item.cncl_cfrm_qty)
                    rejected_qty = _parse_nonneg_decimal(item.rjct_qty)
                    rjct = item.rjct_rson.strip()
                    is_cancelled = item.cncl_yn.strip().upper() == "Y" or (
                        cancelled_qty > 0 and remaining_qty == 0 and (order_qty == 0 or filled_qty < order_qty)
                    )
                    if is_cancelled and (order_qty == 0 or filled_qty < order_qty):
                        st = OrderStatus.CANCELLED
                    elif filled_qty > 0 and (remaining_qty == 0 or (order_qty > 0 and filled_qty >= order_qty)):
                        st = OrderStatus.FILLED
                    elif filled_qty > 0 and remaining_qty > 0:
                        st = OrderStatus.PARTIALLY_FILLED
                    elif (rjct or rejected_qty > 0) and filled_qty == 0:
                        st = OrderStatus.REJECTED
                    elif is_cancelled:
                        st = OrderStatus.CANCELLED
                    else:
                        st = OrderStatus.SUBMITTED
                    side = OrderSide.SELL if item.sll_buy_dvsn_cd.strip() == "01" else OrderSide.BUY
                    ex_kr = Exchange.NXT if item.excg_id_dvsn_cd.strip().upper() == "NXT" else Exchange.KRX
                    fills.append(
                        BrokerOrderFill(
                            broker_order_id=odno,
                            symbol=Symbol(exchange=ex_kr, ticker=ticker),
                            side=side,
                            order_qty=order_qty,
                            filled_qty=filled_qty,
                            remaining_qty=remaining_qty,
                            avg_fill_price=avg_price if filled_qty > 0 else None,
                            status=st,
                            rejection_reason=rjct or None,
                            limit_price=_parse_positive_decimal(item.ord_unpr),
                            ordered_at_utc=_parse_order_time_utc(item.ord_dt, item.ord_tmd),
                            is_amendment=_is_amendment(odno, item.orgn_odno),
                            cancelled_qty=cancelled_qty if cancelled_qty > 0 else None,
                            as_of_utc=now,
                        )
                    )
                cont = self._last_tr_cont
                next_fk = str(raw.get("ctx_area_fk100", "")).strip()
                next_nk = str(raw.get("ctx_area_nk100", "")).strip()
                if cont not in ("M", "F"):
                    break
                if (not next_fk and not next_nk) or (next_fk == kr_fk and next_nk == kr_nk):
                    if require_complete:
                        raise OrderListTooLongError(truncated, fills)
                    break
                kr_fk, kr_nk = next_fk, next_nk
            else:
                if require_complete:
                    raise OrderListTooLongError(truncated, fills)
            return tuple(fills)

        us_fk, us_nk = "", ""
        seen_us: set[tuple[str, ...]] = set()
        # Paper accounts take blanks only and return everything. Live ones want the wildcard.
        everything = "" if self._mode is TradingMode.PAPER else "%"
        # KIS keeps a cancelled US order as it was and adds a row for the cancellation.
        cancel_rows: set[str] = set()
        for page in range(max_pages):
            self._last_tr_cont = ""
            raw_us = await self._request(
                "GET",
                "/uapi/overseas-stock/v1/trading/inquire-ccnl",
                tr_id=tr_id,
                params={
                    "CANO": self._creds.account_no,
                    "ACNT_PRDT_CD": self._creds.account_product_code,
                    "PDNO": symbol.ticker if symbol is not None else everything,
                    "ORD_STRT_DT": start_str,
                    "ORD_END_DT": end_str,
                    "SLL_BUY_DVSN": "00",
                    "CCLD_NCCS_DVSN": "00",
                    "OVRS_EXCG_CD": everything,
                    "SORT_SQN": "DS",
                    "ORD_DT": "",
                    "ORD_GNO_BRNO": "",
                    "ODNO": "",
                    "CTX_AREA_NK200": us_nk,
                    "CTX_AREA_FK200": us_fk,
                },
                idempotent=True,
                tr_cont="N" if page > 0 else "",
            )
            if require_complete and "output" not in raw_us:
                raise BrokerUnavailableError("KIS order list response has no order rows field.")
            parsed_us = KisOverseasFillsResponse.model_validate(raw_us)
            for us_item in parsed_us.output:
                if require_complete:
                    _require_usable_fill_row(
                        us_item.odno,
                        us_item.pdno,
                        us_item.ovrs_excg_cd,
                        side_code=us_item.sll_buy_dvsn_cd,
                    )
                odno = us_item.odno.strip()
                ticker = us_item.pdno.strip().upper()
                us_key = (odno, ticker, us_item.sll_buy_dvsn_cd) if require_complete else (odno,)
                if not odno or not ticker or us_key in seen_us:
                    continue
                seen_us.add(us_key)
                try:
                    ex = from_kis_overseas_exchange(us_item.ovrs_excg_cd)
                except ValueError:
                    continue
                order_qty = _parse_nonneg_decimal(us_item.ft_ord_qty)
                filled_qty = _parse_nonneg_decimal(us_item.ft_ccld_qty)
                remaining_qty = (
                    _parse_nonneg_decimal(us_item.nccs_qty)
                    if us_item.nccs_qty.strip()
                    else max(Decimal("0"), order_qty - filled_qty)
                )
                avg_price = _parse_positive_decimal(us_item.ft_ccld_unpr3)
                stat_name = us_item.prcs_stat_name.strip()
                rjct = us_item.rjct_rson.strip()
                amends = _is_amendment(odno, us_item.orgn_odno)
                if amends and us_item.rvse_cncl_dvsn.strip() == "02" and not (rjct or "거부" in stat_name):
                    cancel_rows.add(us_item.orgn_odno.strip().lstrip("0"))
                us_cancelled = "취소" in stat_name and (order_qty == 0 or filled_qty < order_qty)
                if us_cancelled:
                    st = OrderStatus.CANCELLED
                elif filled_qty > 0 and filled_qty >= order_qty:
                    st = OrderStatus.FILLED
                elif filled_qty > 0:
                    st = OrderStatus.PARTIALLY_FILLED
                elif (rjct or "거부" in stat_name) and filled_qty == 0:
                    st = OrderStatus.REJECTED
                elif "취소" in stat_name and filled_qty == 0:
                    st = OrderStatus.CANCELLED
                else:
                    st = OrderStatus.SUBMITTED
                side = OrderSide.SELL if us_item.sll_buy_dvsn_cd.strip() == "01" else OrderSide.BUY
                fills.append(
                    BrokerOrderFill(
                        broker_order_id=odno,
                        symbol=Symbol(exchange=ex, ticker=ticker),
                        side=side,
                        order_qty=order_qty,
                        filled_qty=filled_qty,
                        remaining_qty=remaining_qty,
                        avg_fill_price=avg_price if filled_qty > 0 else None,
                        status=st,
                        rejection_reason=rjct or None,
                        limit_price=_parse_positive_decimal(us_item.ft_ord_unpr3),
                        ordered_at_utc=_parse_order_time_utc(
                            us_item.dmst_ord_dt, us_item.thco_ord_tmd
                        ),
                        is_amendment=amends,
                        as_of_utc=now,
                    )
                )
            cont = self._last_tr_cont
            next_fk = str(raw_us.get("ctx_area_fk200", "")).strip()
            next_nk = str(raw_us.get("ctx_area_nk200", "")).strip()
            if cont not in ("M", "F"):
                break
            if (not next_fk and not next_nk) or (next_fk == us_fk and next_nk == us_nk):
                if require_complete:
                    raise OrderListTooLongError(truncated, fills)
                break
            us_fk, us_nk = next_fk, next_nk
        else:
            if require_complete:
                raise OrderListTooLongError(truncated, fills)
        return tuple(
            fill.model_copy(update={"status": OrderStatus.CANCELLED})
            if fill.status in (OrderStatus.SUBMITTED, OrderStatus.PARTIALLY_FILLED)
            and fill.remaining_qty == 0
            and fill.broker_order_id.lstrip("0") in cancel_rows
            else fill
            for fill in fills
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
        check_kill_switch: bool = False,
        tr_cont: str = "",
    ) -> dict[str, Any]:
        self._last_tr_cont = ""
        max_attempts = 3 if idempotent else 1
        refreshed_once = False

        for attempt in range(max_attempts):
            await self._limiter.acquire()
            token = await self._tokens.get_token()
            if check_kill_switch:
                # Final Kill Switch check AFTER rate-limit/token waits, right before HTTP POST (P0-07)
                ks = await self._store.get_kill_switch()
                if ks.active:
                    raise KillSwitchActiveError(
                        f"Order blocked by Kill Switch immediately before broker POST: {ks.reason}"
                    )
            headers = {
                "content-type": "application/json; charset=utf-8",
                "authorization": f"Bearer {token}",
                "appkey": self._creds.app_key,
                "appsecret": self._creds.app_secret,
                "tr_id": tr_id,
                "custtype": "P",
            }
            if tr_cont:
                headers["tr_cont"] = tr_cont
            url = f"{self._base_url}{path}"
            try:
                # The timeouts of the client start again with every byte.
                async with asyncio.timeout(_REQUEST_SECONDS):
                    resp = await self._client.request(
                        method, url, headers=headers, params=params, json=json_body
                    )
            except (httpx.HTTPError, TimeoutError) as exc:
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
                    self._last_tr_cont = resp.headers.get("tr_cont", "").strip().upper()
                    return raw_dict

                if env.msg_cd == KIS_ERR_TOKEN_EXPIRED and idempotent and not refreshed_once:
                    refreshed_once = True
                    await self._tokens.get_token(force_refresh=True, failed_token=token)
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

            # Non-idempotent POST with HTTP 2xx but malformed/missing JSON envelope is uncertain (P0-06)
            if not idempotent and resp.status_code < 400:
                raise BrokerUnavailableError(
                    f"KIS ambiguous HTTP {resp.status_code} non-JSON response on {path}"
                )

            raise BrokerRejectedError(f"KIS unexpected HTTP {resp.status_code} response on {path}")

        raise BrokerRateLimitError(f"KIS request exhausted retries on {path}")
