"""Korean OpenDART 5% major shareholder & insider buy disclosure tracker (B.2, B.3, G.4, G.6)."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal
from zoneinfo import ZoneInfo

import httpx

from app.db.store import StateStore
from app.domain.models import Currency, Exchange, Symbol
from app.market.smart_money_models import (
    DisclosureSource,
    SmartMoneyDataOrigin,
    SmartMoneyEvent,
    SmartMoneyFeedResponse,
    compute_cluster_counts,
    compute_disclosure_lag_days,
    query_smart_money_filings,
    upsert_smart_money_filings,
)
from app.market.symbols import lookup_catalog_symbol

DECIMAL_ZERO = Decimal("0")
QUANT_2 = Decimal("0.01")
QUANT_4 = Decimal("0.0001")
DEFAULT_CACHE_TTL_SECONDS = 6 * 3600
_KR_TZ = ZoneInfo("Asia/Seoul")

_EXCLUDED_NON_MARKET_KEYWORDS: tuple[str, ...] = (
    "무상증자",
    "액면분할",
    "합병",
    "상속",
    "증여",
    "전환사채",
)

# Curated flagship KRX ticker -> (8-digit OpenDART corp_code, name_ko, name_en)
KR_CORP_CODE_MAP: dict[str, tuple[str, str, str]] = {
    "005930": ("00126380", "삼성전자", "Samsung Electronics"),
    "000660": ("00164779", "SK하이닉스", "SK Hynix"),
    "005380": ("00164742", "현대차", "Hyundai Motor"),
    "000270": ("00164529", "기아", "Kia"),
    "035420": ("00266961", "NAVER", "Naver"),
    "035720": ("00258801", "카카오", "Kakao"),
    "012450": ("00126186", "한화에어로스페이스", "Hanwha Aerospace"),
    "267260": ("01207761", "HD현대일렉트릭", "HD Hyundai Electric"),
    "068270": ("00413046", "셀트리온", "Celltrion"),
    "105560": ("00688996", "KB금융", "KB Financial Group"),
    "373220": ("01515323", "LG에너지솔루션", "LG Energy Solution"),
    "207940": ("00877059", "삼성바이오로직스", "Samsung Biologics"),
    "005490": ("00155319", "POSCO홀딩스", "POSCO Holdings"),
    "006400": ("00126362", "삼성SDI", "Samsung SDI"),
    "051910": ("00356361", "LG화학", "LG Chem"),
    "329180": ("01390344", "HD현대중공업", "HD Hyundai Heavy Industries"),
    "042700": ("00159616", "한미반도체", "Hanmi Semiconductor"),
    "259960": ("00991167", "크래프톤", "Krafton"),
}

_DEFAULT_SCAN_TICKERS: tuple[str, ...] = (
    "005930",
    "000660",
    "005380",
    "035420",
    "012450",
    "267260",
    "068270",
    "105560",
)


def _parse_decimal(raw: Any) -> Decimal | None:
    if raw is None:
        return None
    cleaned = str(raw).strip().replace(",", "").replace("%", "")
    if not cleaned or cleaned in {"-", "--", "N/A"}:
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _parse_kr_date(raw: Any) -> date | None:
    text = str(raw or "").strip()
    if not text:
        return None
    digits = re.sub(r"\D", "", text)
    if len(digits) == 8:
        try:
            return date(int(digits[0:4]), int(digits[4:6]), int(digits[6:8]))
        except ValueError:
            return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _conservative_kr_filed_at_utc(rcept_date: date) -> datetime:
    """Return 18:00 KST (09:00 UTC) so Time Machine strictly enters no earlier than T+1 KRX open."""
    return datetime(
        rcept_date.year,
        rcept_date.month,
        rcept_date.day,
        18,
        0,
        0,
        tzinfo=_KR_TZ,
    ).astimezone(UTC)


def _contains_excluded_reason(*texts: str) -> bool:
    combined = " ".join(texts)
    return any(keyword in combined for keyword in _EXCLUDED_NON_MARKET_KEYWORDS)


def _resolve_kr_names(
    ticker: str,
    corp_name: str,
    name_ko: str | None,
    name_en: str | None,
) -> tuple[str, str]:
    catalog = lookup_catalog_symbol(Exchange.KRX, ticker)
    mapped = KR_CORP_CODE_MAP.get(ticker)
    resolved_ko = (
        name_ko
        or (catalog.name_ko if catalog is not None else None)
        or (mapped[1] if mapped is not None else None)
        or corp_name.strip()
        or ticker
    )
    resolved_en = (
        name_en
        or (catalog.name_en if catalog is not None else None)
        or (mapped[2] if mapped is not None else None)
        or resolved_ko
    )
    return (resolved_ko, resolved_en)


def parse_opendart_majorstock(
    rows: Sequence[Mapping[str, Any]],
    *,
    ticker: str,
    name_ko: str | None = None,
    name_en: str | None = None,
    data_origin: SmartMoneyDataOrigin = "live_api",
) -> list[SmartMoneyEvent]:
    """Parse OpenDART majorstock.json rows, keeping ONLY net share & ratio increases from market buys."""
    ticker_clean = ticker.strip().upper()
    symbol = Symbol(exchange=Exchange.KRX, ticker=ticker_clean)
    events: list[SmartMoneyEvent] = []

    for idx, row in enumerate(rows):
        delta_shares = _parse_decimal(row.get("stkqy_irds"))
        delta_rate = _parse_decimal(row.get("stkrt_irds"))
        if delta_shares is None or delta_shares <= DECIMAL_ZERO:
            continue
        if delta_rate is None or delta_rate <= DECIMAL_ZERO:
            continue

        report_resn = str(row.get("report_resn") or "").strip()
        report_tp = str(row.get("report_tp") or "").strip()
        if _contains_excluded_reason(report_resn, report_tp):
            continue

        rcept_no = str(row.get("rcept_no") or "").strip()
        rcept_d = _parse_kr_date(row.get("rcept_dt"))
        if not rcept_no or rcept_d is None:
            continue

        trade_d = _parse_kr_date(row.get("ctr_dt")) or rcept_d
        filed_at_utc = _conservative_kr_filed_at_utc(rcept_d)
        corp_name = str(row.get("corp_name") or "").strip()
        resolved_ko, resolved_en = _resolve_kr_names(ticker_clean, corp_name, name_ko, name_en)
        actor = str(row.get("repror") or "").strip() or "대량보유자"
        post_shares = _parse_decimal(row.get("stkqy"))
        lag_days = compute_disclosure_lag_days(
            exchange=Exchange.KRX,
            trade_date_iso=trade_d.isoformat(),
            filed_at_utc=filed_at_utc,
        )
        note_text = report_resn or report_tp or "5% 대량보유 지분 확대 공시"

        events.append(
            SmartMoneyEvent(
                event_id=f"opendart_major:{rcept_no}:{symbol.canonical}:{idx}",
                source="opendart_major",
                data_origin=data_origin,
                symbol=symbol,
                name_ko=resolved_ko,
                name_en=resolved_en,
                actor_name=actor,
                actor_role="5% 대량보유자",
                action_code="MAJOR_ADD",
                currency=Currency.KRW,
                shares=delta_shares.quantize(QUANT_4, rounding=ROUND_HALF_UP),
                price=None,
                amount=None,
                ownership_delta_pct=delta_rate.quantize(QUANT_2, rounding=ROUND_HALF_UP),
                post_transaction_shares=(
                    post_shares.quantize(QUANT_4, rounding=ROUND_HALF_UP)
                    if post_shares is not None and post_shares >= DECIMAL_ZERO
                    else None
                ),
                trade_date=trade_d.isoformat(),
                filed_at_utc=filed_at_utc,
                disclosure_lag_days=lag_days,
                cluster_count=1,
                accession_no=rcept_no,
                filing_url=f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept_no}",
                note=note_text[:500],
            )
        )

    return compute_cluster_counts(events, window_days=14)


def parse_opendart_elestock(
    rows: Sequence[Mapping[str, Any]],
    *,
    ticker: str,
    name_ko: str | None = None,
    name_en: str | None = None,
    data_origin: SmartMoneyDataOrigin = "live_api",
) -> list[SmartMoneyEvent]:
    """Parse OpenDART elestock.json rows, keeping ONLY net share increases by executives/insiders."""
    ticker_clean = ticker.strip().upper()
    symbol = Symbol(exchange=Exchange.KRX, ticker=ticker_clean)
    events: list[SmartMoneyEvent] = []

    for idx, row in enumerate(rows):
        delta_shares = _parse_decimal(row.get("sp_stock_lmp_irds_cnt"))
        if delta_shares is None or delta_shares <= DECIMAL_ZERO:
            continue

        report_resn = str(row.get("report_resn") or "").strip()
        if report_resn and _contains_excluded_reason(report_resn):
            continue

        rcept_no = str(row.get("rcept_no") or "").strip()
        rcept_d = _parse_kr_date(row.get("rcept_dt"))
        if not rcept_no or rcept_d is None:
            continue

        trade_d = _parse_kr_date(row.get("trd_dt")) or rcept_d
        filed_at_utc = _conservative_kr_filed_at_utc(rcept_d)
        corp_name = str(row.get("corp_name") or "").strip()
        resolved_ko, resolved_en = _resolve_kr_names(ticker_clean, corp_name, name_ko, name_en)
        actor = str(row.get("repror") or "").strip() or "임원·주요주주"

        role_parts: list[str] = []
        ofcps = str(row.get("isu_exctv_ofcps") or "").strip()
        rgist = str(row.get("isu_exctv_rgist_at") or "").strip()
        main_sh = str(row.get("isu_main_shrholdr") or "").strip()
        if ofcps and ofcps != "-":
            role_parts.append(ofcps)
        elif rgist and rgist not in {"-", "N"}:
            role_parts.append(rgist)
        if main_sh and main_sh not in {"-", "N"}:
            role_parts.append(main_sh)
        actor_role = " · ".join(role_parts) if role_parts else "임원·주요주주"

        delta_rate = _parse_decimal(row.get("sp_stock_lmp_irds_rate"))
        post_shares = _parse_decimal(row.get("sp_stock_lmp_cnt"))
        lag_days = compute_disclosure_lag_days(
            exchange=Exchange.KRX,
            trade_date_iso=trade_d.isoformat(),
            filed_at_utc=filed_at_utc,
        )

        events.append(
            SmartMoneyEvent(
                event_id=f"opendart_insider:{rcept_no}:{symbol.canonical}:{idx}",
                source="opendart_insider",
                data_origin=data_origin,
                symbol=symbol,
                name_ko=resolved_ko,
                name_en=resolved_en,
                actor_name=actor,
                actor_role=actor_role,
                action_code="INSIDER_BUY",
                currency=Currency.KRW,
                shares=delta_shares.quantize(QUANT_4, rounding=ROUND_HALF_UP),
                price=None,
                amount=None,
                ownership_delta_pct=(
                    delta_rate.quantize(QUANT_2, rounding=ROUND_HALF_UP)
                    if delta_rate is not None
                    else None
                ),
                post_transaction_shares=(
                    post_shares.quantize(QUANT_4, rounding=ROUND_HALF_UP)
                    if post_shares is not None and post_shares >= DECIMAL_ZERO
                    else None
                ),
                trade_date=trade_d.isoformat(),
                filed_at_utc=filed_at_utc,
                disclosure_lag_days=lag_days,
                cluster_count=1,
                accession_no=rcept_no,
                filing_url=f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept_no}",
                note=(report_resn or "임원·주요주주 특정증권등 장내 매수")[:500],
            )
        )

    return compute_cluster_counts(events, window_days=14)


def _curated_opendart_snapshot() -> list[SmartMoneyEvent]:
    """Clearly labeled curated KRX OpenDART snapshot used when OPENDART_API_KEY is unset."""
    raw_events = [
        SmartMoneyEvent(
            event_id="opendart_insider:20261210000412:KRX:005930:0",
            source="opendart_insider",
            data_origin="curated_snapshot",
            symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
            name_ko="삼성전자",
            name_en="Samsung Electronics",
            actor_name="전영현",
            actor_role="부회장 · 대표이사",
            action_code="INSIDER_BUY",
            currency=Currency.KRW,
            shares=Decimal("5000"),
            price=Decimal("58500"),
            amount=Decimal("292500000"),
            ownership_delta_pct=Decimal("0.01"),
            post_transaction_shares=Decimal("17000"),
            trade_date="2026-12-08",
            filed_at_utc=_conservative_kr_filed_at_utc(date(2026, 12, 10)),
            disclosure_lag_days=2,
            cluster_count=2,
            accession_no="20261210000412",
            filing_url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261210000412",
            note="임원 장내매수 책임경영 (스냅샷 예시)",
        ),
        SmartMoneyEvent(
            event_id="opendart_insider:20261211000289:KRX:005930:0",
            source="opendart_insider",
            data_origin="curated_snapshot",
            symbol=Symbol(exchange=Exchange.KRX, ticker="005930"),
            name_ko="삼성전자",
            name_en="Samsung Electronics",
            actor_name="노태문",
            actor_role="사장 · 등기임원",
            action_code="INSIDER_BUY",
            currency=Currency.KRW,
            shares=Decimal("3000"),
            price=Decimal("59000"),
            amount=Decimal("177000000"),
            ownership_delta_pct=Decimal("0.01"),
            post_transaction_shares=Decimal("26000"),
            trade_date="2026-12-09",
            filed_at_utc=_conservative_kr_filed_at_utc(date(2026, 12, 11)),
            disclosure_lag_days=2,
            cluster_count=2,
            accession_no="20261211000289",
            filing_url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261211000289",
            note="임원 장내매수 책임경영 (스냅샷 예시)",
        ),
        SmartMoneyEvent(
            event_id="opendart_major:20261209000601:KRX:012450:0",
            source="opendart_major",
            data_origin="curated_snapshot",
            symbol=Symbol(exchange=Exchange.KRX, ticker="012450"),
            name_ko="한화에어로스페이스",
            name_en="Hanwha Aerospace",
            actor_name="국민연금공단",
            actor_role="5% 대량보유자",
            action_code="MAJOR_ADD",
            currency=Currency.KRW,
            shares=Decimal("185000"),
            price=None,
            amount=None,
            ownership_delta_pct=Decimal("0.41"),
            post_transaction_shares=Decimal("4120000"),
            trade_date="2026-12-03",
            filed_at_utc=_conservative_kr_filed_at_utc(date(2026, 12, 9)),
            disclosure_lag_days=6,
            cluster_count=1,
            accession_no="20261209000601",
            filing_url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261209000601",
            note="단순투자 목적 장내매수 지분 확대 (스냅샷 예시)",
        ),
        SmartMoneyEvent(
            event_id="opendart_major:20261205000334:KRX:267260:0",
            source="opendart_major",
            data_origin="curated_snapshot",
            symbol=Symbol(exchange=Exchange.KRX, ticker="267260"),
            name_ko="HD현대일렉트릭",
            name_en="HD Hyundai Electric",
            actor_name="국민연금공단",
            actor_role="5% 대량보유자",
            action_code="MAJOR_ADD",
            currency=Currency.KRW,
            shares=Decimal("92000"),
            price=None,
            amount=None,
            ownership_delta_pct=Decimal("0.26"),
            post_transaction_shares=Decimal("3245000"),
            trade_date="2026-12-01",
            filed_at_utc=_conservative_kr_filed_at_utc(date(2026, 12, 5)),
            disclosure_lag_days=4,
            cluster_count=1,
            accession_no="20261205000334",
            filing_url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261205000334",
            note="장내매수 지분 확대 (스냅샷 예시)",
        ),
        SmartMoneyEvent(
            event_id="opendart_insider:20261204000188:KRX:068270:0",
            source="opendart_insider",
            data_origin="curated_snapshot",
            symbol=Symbol(exchange=Exchange.KRX, ticker="068270"),
            name_ko="셀트리온",
            name_en="Celltrion",
            actor_name="서정진",
            actor_role="회장 · 이사회 의장",
            action_code="INSIDER_BUY",
            currency=Currency.KRW,
            shares=Decimal("12000"),
            price=Decimal("184000"),
            amount=Decimal("2208000000"),
            ownership_delta_pct=Decimal("0.01"),
            post_transaction_shares=Decimal("8120000"),
            trade_date="2026-12-02",
            filed_at_utc=_conservative_kr_filed_at_utc(date(2026, 12, 4)),
            disclosure_lag_days=2,
            cluster_count=1,
            accession_no="20261204000188",
            filing_url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20261204000188",
            note="경영진 장내 자사주 매입 (스냅샷 예시)",
        ),
    ]
    return compute_cluster_counts(raw_events, window_days=14)


def _sources_for_kind(
    kind: Literal["all", "major", "insider"],
) -> tuple[DisclosureSource, ...]:
    if kind == "major":
        return ("opendart_major",)
    if kind == "insider":
        return ("opendart_insider",)
    return ("opendart_major", "opendart_insider")


def _filter_opendart_events(
    events: list[SmartMoneyEvent],
    *,
    ticker: str | None,
    kind: Literal["all", "major", "insider"],
    limit: int,
) -> list[SmartMoneyEvent]:
    ticker_clean = ticker.strip().upper() if ticker else ""
    allowed_sources = set(_sources_for_kind(kind))
    filtered = [
        ev
        for ev in events
        if ev.source in allowed_sources
        and (not ticker_clean or ev.symbol.ticker == ticker_clean)
    ]
    filtered.sort(key=lambda e: e.filed_at_utc, reverse=True)
    return filtered[: max(1, min(limit, 100))]


class OpenDartTracker:
    """Async OpenDART majorstock & elestock disclosure tracker with fail-soft unconfigured handling."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        store: StateStore | None = None,
        http_client: httpx.AsyncClient | None = None,
        cache_ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
    ) -> None:
        raw_key = os.getenv("OPENDART_API_KEY", "") if api_key is None else api_key
        self._api_key = raw_key.strip()
        self._store = store
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=15.0)
        self._cache_ttl_seconds = max(0, cache_ttl_seconds)

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    async def close(self) -> None:
        """Close owned async HTTP client cleanly (B.3)."""
        if self._owns_client:
            await self._client.aclose()

    async def _fetch_endpoint(
        self,
        endpoint: Literal["majorstock.json", "elestock.json"],
        *,
        corp_code: str,
    ) -> list[Mapping[str, Any]]:
        url = f"https://opendart.fss.or.kr/api/{endpoint}"
        resp = await self._client.get(
            url,
            params={"crtfc_key": self._api_key, "corp_code": corp_code},
        )
        resp.raise_for_status()
        payload: Any = resp.json()
        if not isinstance(payload, dict):
            return []
        status_code = str(payload.get("status", ""))
        if status_code == "013":
            # 013 = 조회된 데이타가 없습니다 (normal empty response)
            return []
        if status_code != "000":
            raise ValueError(f"OpenDART error status={status_code}: {payload.get('message', '')}")
        rows = payload.get("list")
        if not isinstance(rows, list):
            return []
        return [row for row in rows if isinstance(row, Mapping)]

    async def list_filings(
        self,
        *,
        ticker: str | None = None,
        kind: Literal["all", "major", "insider"] = "all",
        refresh: bool = False,
        include_samples: bool = True,
        limit: int = 40,
    ) -> SmartMoneyFeedResponse:
        """Fetch Korean OpenDART 5% major shareholder and insider buy filings (fail-soft)."""
        now = datetime.now(UTC)
        bounded_limit = max(1, min(limit, 100))
        ticker_clean = ticker.strip().upper() if ticker else None

        if not self.configured:
            if not include_samples:
                return SmartMoneyFeedResponse(
                    source="opendart",
                    configured=False,
                    data_origin="unconfigured",
                    items=(),
                    total=0,
                    fetched_at_utc=now,
                    notice=(
                        "OPENDART_API_KEY가 설정되지 않았습니다. "
                        "백엔드 환경변수 OPENDART_API_KEY를 입력하면 한국 5% 대량보유·임원 매수 실시간 공시를 조회할 수 있습니다."
                    ),
                )
            sample_items = _filter_opendart_events(
                _curated_opendart_snapshot(),
                ticker=ticker_clean,
                kind=kind,
                limit=bounded_limit,
            )
            return SmartMoneyFeedResponse(
                source="opendart",
                configured=False,
                data_origin="curated_snapshot",
                items=tuple(sample_items),
                total=len(sample_items),
                fetched_at_utc=now,
                notice=(
                    "OPENDART_API_KEY가 미설정 상태입니다. "
                    "실시간 공시 대신 이해를 돕기 위한 한국 주요 공시 예시 스냅샷을 표시하고 있습니다."
                ),
            )

        sources = _sources_for_kind(kind)
        if self._store is not None and not refresh and self._cache_ttl_seconds > 0:
            cached, newest = await query_smart_money_filings(
                self._store,
                sources=sources,
                ticker=ticker_clean,
                max_age_seconds=self._cache_ttl_seconds,
                limit=bounded_limit,
                now_utc=now,
            )
            if cached and newest is not None:
                clustered = compute_cluster_counts(cached, window_days=14)
                return SmartMoneyFeedResponse(
                    source="opendart",
                    configured=True,
                    data_origin="sqlite_cache",
                    items=tuple(clustered[:bounded_limit]),
                    total=len(clustered),
                    fetched_at_utc=newest,
                    notice="6시간 SQLite 로컬 캐시에서 불러온 한국 OpenDART 공시입니다.",
                )

        targets: list[tuple[str, str, str, str]] = []
        if ticker_clean:
            mapped = KR_CORP_CODE_MAP.get(ticker_clean)
            if mapped is not None:
                targets.append((ticker_clean, mapped[0], mapped[1], mapped[2]))
        else:
            for tk in _DEFAULT_SCAN_TICKERS:
                corp_code, n_ko, n_en = KR_CORP_CODE_MAP[tk]
                targets.append((tk, corp_code, n_ko, n_en))

        live_events: list[SmartMoneyEvent] = []
        had_success = False
        for tk, corp_code, n_ko, n_en in targets:
            if kind in ("all", "major"):
                try:
                    major_rows = await self._fetch_endpoint(
                        "majorstock.json", corp_code=corp_code
                    )
                    had_success = True
                    live_events.extend(
                        parse_opendart_majorstock(
                            major_rows,
                            ticker=tk,
                            name_ko=n_ko,
                            name_en=n_en,
                            data_origin="live_api",
                        )
                    )
                except (httpx.HTTPError, ValueError):
                    pass

            if kind in ("all", "insider"):
                try:
                    ele_rows = await self._fetch_endpoint(
                        "elestock.json", corp_code=corp_code
                    )
                    had_success = True
                    live_events.extend(
                        parse_opendart_elestock(
                            ele_rows,
                            ticker=tk,
                            name_ko=n_ko,
                            name_en=n_en,
                            data_origin="live_api",
                        )
                    )
                except (httpx.HTTPError, ValueError):
                    pass

        if had_success and live_events:
            clustered = compute_cluster_counts(live_events, window_days=14)
            if self._store is not None:
                await upsert_smart_money_filings(
                    self._store,
                    clustered,
                    fetched_at_utc=now,
                )
            filtered = _filter_opendart_events(
                clustered,
                ticker=ticker_clean,
                kind=kind,
                limit=bounded_limit,
            )
            return SmartMoneyFeedResponse(
                source="opendart",
                configured=True,
                data_origin="live_api",
                items=tuple(filtered),
                total=len(filtered),
                fetched_at_utc=now,
                notice="OpenDART 공식 API에서 순매수 지분 증가 공시만 필터링했습니다 (보수적 18:00 KST 기준).",
            )

        if had_success and not live_events:
            return SmartMoneyFeedResponse(
                source="opendart",
                configured=True,
                data_origin="live_api",
                items=(),
                total=0,
                fetched_at_utc=now,
                notice="조회된 OpenDART 공시 중 순매수 증가 건이 없습니다.",
            )

        if not include_samples:
            return SmartMoneyFeedResponse(
                source="opendart",
                configured=True,
                data_origin="curated_snapshot",
                items=(),
                total=0,
                fetched_at_utc=now,
                notice="OpenDART API 연결에 일시적인 오류가 발생했습니다.",
            )

        fallback_items = _filter_opendart_events(
            _curated_opendart_snapshot(),
            ticker=ticker_clean,
            kind=kind,
            limit=bounded_limit,
        )
        return SmartMoneyFeedResponse(
            source="opendart",
            configured=True,
            data_origin="curated_snapshot",
            items=tuple(fallback_items),
            total=len(fallback_items),
            fetched_at_utc=now,
            notice="OpenDART API 연결이 원활하지 않아 큐레이션된 스냅샷 예시를 표시합니다.",
        )
