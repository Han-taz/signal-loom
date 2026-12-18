"""Official SEC EDGAR Form 4 open-market insider purchase tracker (B.2, B.3, G.4, G.6)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

import httpx

from app.db.store import StateStore
from app.domain.models import Currency, Exchange, Symbol
from app.market.smart_money_models import (
    SmartMoneyDataOrigin,
    SmartMoneyEvent,
    SmartMoneyFeedResponse,
    compute_cluster_counts,
    compute_disclosure_lag_days,
    query_smart_money_filings,
    require_utc,
    upsert_smart_money_filings,
)
from app.market.symbols import lookup_catalog_symbol

DECIMAL_ZERO = Decimal("0")
DECIMAL_HUNDRED = Decimal("100")
QUANT_2 = Decimal("0.01")
QUANT_4 = Decimal("0.0001")
DEFAULT_CACHE_TTL_SECONDS = 6 * 3600

_SEC_HEADERS: dict[str, str] = {
    "User-Agent": "SignalLoom/0.1 (open-source-portfolio-tracker; contact@devshow.me)",
    "Accept-Encoding": "gzip, deflate",
}

_XSLT_PREFIX_RE = re.compile(r"^/?xsl[^/]*/", re.IGNORECASE)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Curated flagship US issuers monitored by default for Form 4 open-market buys:
# ticker -> (10-digit CIK, Exchange, Issuer Name)
US_FORM4_ISSUERS: dict[str, tuple[str, Exchange, str]] = {
    "NVDA": ("0001045810", Exchange.NASDAQ, "NVIDIA CORP"),
    "AAPL": ("0000320193", Exchange.NASDAQ, "APPLE INC"),
    "MSFT": ("0000789019", Exchange.NASDAQ, "MICROSOFT CORP"),
    "AMZN": ("0001018724", Exchange.NASDAQ, "AMAZON COM INC"),
    "META": ("0001326801", Exchange.NASDAQ, "META PLATFORMS INC"),
    "GOOGL": ("0001652044", Exchange.NASDAQ, "ALPHABET INC"),
    "TSLA": ("0001318605", Exchange.NASDAQ, "TESLA INC"),
    "AVGO": ("0001730168", Exchange.NASDAQ, "BROADCOM INC"),
    "PLTR": ("0001321655", Exchange.NASDAQ, "PALANTIR TECHNOLOGIES INC"),
    "AMD": ("0000002488", Exchange.NASDAQ, "ADVANCED MICRO DEVICES INC"),
    "JPM": ("0000019617", Exchange.NYSE, "JPMORGAN CHASE & CO"),
    "UNH": ("0000731766", Exchange.NYSE, "UNITEDHEALTH GROUP INC"),
    "LLY": ("0000059478", Exchange.NYSE, "ELI LILLY & CO"),
    "ORCL": ("0001341439", Exchange.NYSE, "ORACLE CORP"),
    "COIN": ("0001679788", Exchange.NASDAQ, "COINBASE GLOBAL INC"),
}

_DEFAULT_SCAN_TICKERS: tuple[str, ...] = (
    "NVDA",
    "MSFT",
    "AAPL",
    "AMZN",
    "META",
    "UNH",
    "JPM",
    "LLY",
)


def strip_xslt_prefix(document_path: str) -> str:
    """Strip SEC EDGAR XSLT viewer prefixes (e.g. 'xslF345X05/form4.xml' -> 'form4.xml')."""
    cleaned = document_path.strip()
    while _XSLT_PREFIX_RE.match(cleaned):
        cleaned = _XSLT_PREFIX_RE.sub("", cleaned, count=1)
    return cleaned.lstrip("/")


def _local_tag(elem: ET.Element) -> str:
    return elem.tag.split("}")[-1]


def _find_child(parent: ET.Element, tag_name: str) -> ET.Element | None:
    for child in parent:
        if _local_tag(child) == tag_name:
            return child
    return None


def _find_children(parent: ET.Element, tag_name: str) -> list[ET.Element]:
    return [child for child in parent if _local_tag(child) == tag_name]


def _child_text(parent: ET.Element | None, *path: str) -> str:
    curr = parent
    for segment in path:
        if curr is None:
            return ""
        curr = _find_child(curr, segment)
    if curr is None or curr.text is None:
        return ""
    return curr.text.strip()


def _parse_decimal(raw: str) -> Decimal | None:
    cleaned = raw.strip().replace(",", "").replace("$", "")
    if not cleaned:
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _parse_acceptance_dt(
    acceptance_dt: datetime | str | None,
    filing_date: str,
) -> datetime:
    """Parse SEC acceptanceDateTime to UTC; falls back to conservative US post-close (21:30Z)."""
    if isinstance(acceptance_dt, datetime):
        return require_utc(acceptance_dt)
    if isinstance(acceptance_dt, str) and acceptance_dt.strip():
        raw = acceptance_dt.strip()
        # Handle ISO 8601 (e.g. "2026-11-18T21:15:00.000Z" or with offset)
        try:
            iso = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
            parsed = datetime.fromisoformat(iso)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.astimezone(UTC)
        except ValueError:
            pass
        # Handle compact SEC 14-digit timestamp YYYYMMDDHHMMSS (Eastern or UTC; treat as UTC conservatively)
        digits = re.sub(r"\D", "", raw)
        if len(digits) >= 14:
            try:
                return datetime(
                    int(digits[0:4]),
                    int(digits[4:6]),
                    int(digits[6:8]),
                    int(digits[8:10]),
                    int(digits[10:12]),
                    int(digits[12:14]),
                    tzinfo=UTC,
                )
            except ValueError:
                pass

    try:
        d = date.fromisoformat(filing_date.strip())
    except ValueError:
        return datetime.now(UTC)
    return datetime(d.year, d.month, d.day, 21, 30, 0, tzinfo=UTC)


def _extract_reporting_owner(root: ET.Element) -> tuple[str, str]:
    owner = _find_child(root, "reportingOwner")
    if owner is None:
        return ("Unknown Insider", "Insider")
    owner_id = _find_child(owner, "reportingOwnerId")
    name = _child_text(owner_id, "rptOwnerName") or "Unknown Insider"

    rel = _find_child(owner, "reportingOwnerRelationship")
    roles: list[str] = []
    if rel is not None:
        is_officer = _child_text(rel, "isOfficer").lower() in {"1", "true"}
        is_director = _child_text(rel, "isDirector").lower() in {"1", "true"}
        is_ten_pct = _child_text(rel, "isTenPercentOwner").lower() in {"1", "true"}
        officer_title = _child_text(rel, "officerTitle")
        if is_officer and officer_title:
            roles.append(officer_title)
        elif is_officer:
            roles.append("Officer")
        if is_director:
            roles.append("Director")
        if is_ten_pct:
            roles.append("10% Owner")
    role_str = " · ".join(roles) if roles else "Insider"
    return (name, role_str)


def parse_form4_xml(
    xml_text: str,
    *,
    ticker: str,
    exchange: Exchange,
    issuer_name: str,
    filing_date: str,
    acceptance_dt: datetime | str | None,
    accession_no: str,
    cik: str,
    data_origin: SmartMoneyDataOrigin = "live_api",
) -> list[SmartMoneyEvent]:
    """Parse SEC Form 4 XML, keeping ONLY cash open-market purchases (code='P', A, shares>0, price>0)."""
    root = ET.fromstring(xml_text)
    actor_name, actor_role = _extract_reporting_owner(root)
    filed_at_utc = _parse_acceptance_dt(acceptance_dt, filing_date)
    symbol = Symbol(exchange=exchange, ticker=ticker.strip().upper())

    catalog = lookup_catalog_symbol(exchange, symbol.ticker)
    name_ko = catalog.name_ko if catalog is not None else issuer_name.strip() or symbol.ticker
    name_en = catalog.name_en if catalog is not None else issuer_name.strip() or symbol.ticker

    cik_clean = re.sub(r"\D", "", cik) or "0"
    cik_int = str(int(cik_clean))
    acc_clean = accession_no.strip()
    acc_compact = acc_clean.replace("-", "")
    filing_url = (
        f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_compact}/{acc_clean}-index.htm"
    )

    non_deriv_table = _find_child(root, "nonDerivativeTable")
    if non_deriv_table is None:
        return []

    events: list[SmartMoneyEvent] = []
    txns = _find_children(non_deriv_table, "nonDerivativeTransaction")
    for idx, txn in enumerate(txns):
        code = _child_text(txn, "transactionCoding", "transactionCode").upper()
        if code != "P":
            continue

        acq_disp = _child_text(
            txn, "transactionAmounts", "transactionAcquiredDisposedCode", "value"
        ).upper()
        if acq_disp != "A":
            continue

        shares = _parse_decimal(
            _child_text(txn, "transactionAmounts", "transactionShares", "value")
        )
        price = _parse_decimal(
            _child_text(txn, "transactionAmounts", "transactionPricePerShare", "value")
        )
        if shares is None or shares <= DECIMAL_ZERO:
            continue
        if price is None or price <= DECIMAL_ZERO:
            continue

        raw_trade_date = _child_text(txn, "transactionDate", "value")
        trade_date = (
            raw_trade_date
            if _ISO_DATE_RE.fullmatch(raw_trade_date)
            else filing_date.strip()
        )
        if not _ISO_DATE_RE.fullmatch(trade_date):
            trade_date = filed_at_utc.date().isoformat()

        amount = (shares * price).quantize(QUANT_2, rounding=ROUND_HALF_UP)

        post_shares = _parse_decimal(
            _child_text(
                txn,
                "postTransactionAmounts",
                "sharesOwnedFollowingTransaction",
                "value",
            )
        )
        ownership_delta_pct: Decimal | None = None
        if post_shares is not None and post_shares > DECIMAL_ZERO:
            prev_shares = post_shares - shares
            if prev_shares > DECIMAL_ZERO:
                ownership_delta_pct = (
                    (shares / prev_shares) * DECIMAL_HUNDRED
                ).quantize(QUANT_2, rounding=ROUND_HALF_UP)
            else:
                ownership_delta_pct = DECIMAL_HUNDRED.quantize(QUANT_2)

        lag_days = compute_disclosure_lag_days(
            exchange=exchange,
            trade_date_iso=trade_date,
            filed_at_utc=filed_at_utc,
        )

        event_id = f"sec_form4:{acc_clean}:{symbol.canonical}:{idx}"
        events.append(
            SmartMoneyEvent(
                event_id=event_id,
                source="sec_form4",
                data_origin=data_origin,
                symbol=symbol,
                name_ko=name_ko,
                name_en=name_en,
                actor_name=actor_name,
                actor_role=actor_role,
                action_code="P",
                currency=Currency.USD,
                shares=shares.quantize(QUANT_4, rounding=ROUND_HALF_UP),
                price=price.quantize(QUANT_4, rounding=ROUND_HALF_UP),
                amount=amount,
                ownership_delta_pct=ownership_delta_pct,
                post_transaction_shares=(
                    post_shares.quantize(QUANT_4, rounding=ROUND_HALF_UP)
                    if post_shares is not None and post_shares >= DECIMAL_ZERO
                    else None
                ),
                trade_date=trade_date,
                filed_at_utc=filed_at_utc,
                disclosure_lag_days=lag_days,
                cluster_count=1,
                accession_no=acc_clean,
                filing_url=filing_url,
                note="SEC Form 4 open-market cash purchase (Code P)",
            )
        )

    return compute_cluster_counts(events, window_days=14)


def _curated_form4_snapshot() -> list[SmartMoneyEvent]:
    """Clearly labeled curated Form 4 snapshot used fail-soft when SEC EDGAR is unreachable."""
    raw_events = [
        SmartMoneyEvent(
            event_id="sec_form4:0001045810-26-000142:NASDAQ:NVDA:0",
            source="sec_form4",
            data_origin="curated_snapshot",
            symbol=Symbol(exchange=Exchange.NASDAQ, ticker="NVDA"),
            name_ko="엔비디아",
            name_en="NVIDIA",
            actor_name="Mark A. Stevens",
            actor_role="Director",
            action_code="P",
            currency=Currency.USD,
            shares=Decimal("5000"),
            price=Decimal("132.40"),
            amount=Decimal("662000.00"),
            ownership_delta_pct=Decimal("4.25"),
            post_transaction_shares=Decimal("122647"),
            trade_date="2026-12-08",
            filed_at_utc=datetime(2026, 12, 10, 21, 18, tzinfo=UTC),
            disclosure_lag_days=2,
            cluster_count=2,
            accession_no="0001045810-26-000142",
            filing_url="https://www.sec.gov/edgar/browse/?CIK=0001045810",
            note="장내 직접 매수 (Form 4 Code P · 스냅샷 예시)",
        ),
        SmartMoneyEvent(
            event_id="sec_form4:0001045810-26-000148:NASDAQ:NVDA:0",
            source="sec_form4",
            data_origin="curated_snapshot",
            symbol=Symbol(exchange=Exchange.NASDAQ, ticker="NVDA"),
            name_ko="엔비디아",
            name_en="NVIDIA",
            actor_name="Tench Coxe",
            actor_role="Director",
            action_code="P",
            currency=Currency.USD,
            shares=Decimal("2500"),
            price=Decimal("133.10"),
            amount=Decimal("332750.00"),
            ownership_delta_pct=Decimal("2.10"),
            post_transaction_shares=Decimal("121547"),
            trade_date="2026-12-09",
            filed_at_utc=datetime(2026, 12, 11, 21, 5, tzinfo=UTC),
            disclosure_lag_days=2,
            cluster_count=2,
            accession_no="0001045810-26-000148",
            filing_url="https://www.sec.gov/edgar/browse/?CIK=0001045810",
            note="장내 직접 매수 (Form 4 Code P · 스냅샷 예시)",
        ),
        SmartMoneyEvent(
            event_id="sec_form4:0000731766-26-000091:NYSE:UNH:0",
            source="sec_form4",
            data_origin="curated_snapshot",
            symbol=Symbol(exchange=Exchange.NYSE, ticker="UNH"),
            name_ko="유나이티드헬스그룹",
            name_en="UnitedHealth Group",
            actor_name="Stephen J. Hemsley",
            actor_role="CEO · Director",
            action_code="P",
            currency=Currency.USD,
            shares=Decimal("2000"),
            price=Decimal("495.00"),
            amount=Decimal("990000.00"),
            ownership_delta_pct=Decimal("6.80"),
            post_transaction_shares=Decimal("31411"),
            trade_date="2026-12-04",
            filed_at_utc=datetime(2026, 12, 6, 21, 30, tzinfo=UTC),
            disclosure_lag_days=2,
            cluster_count=1,
            accession_no="0000731766-26-000091",
            filing_url="https://www.sec.gov/edgar/browse/?CIK=0000731766",
            note="장내 직접 매수 (Form 4 Code P · 스냅샷 예시)",
        ),
        SmartMoneyEvent(
            event_id="sec_form4:0000019617-26-000215:NYSE:JPM:0",
            source="sec_form4",
            data_origin="curated_snapshot",
            symbol=Symbol(exchange=Exchange.NYSE, ticker="JPM"),
            name_ko="JP모건 체이스",
            name_en="JPMorgan Chase",
            actor_name="Daniel Pinto",
            actor_role="President & COO",
            action_code="P",
            currency=Currency.USD,
            shares=Decimal("800"),
            price=Decimal("238.50"),
            amount=Decimal("190800.00"),
            ownership_delta_pct=Decimal("1.45"),
            post_transaction_shares=Decimal("55972"),
            trade_date="2026-12-02",
            filed_at_utc=datetime(2026, 12, 4, 21, 10, tzinfo=UTC),
            disclosure_lag_days=2,
            cluster_count=1,
            accession_no="0000019617-26-000215",
            filing_url="https://www.sec.gov/edgar/browse/?CIK=0000019617",
            note="장내 직접 매수 (Form 4 Code P · 스냅샷 예시)",
        ),
        SmartMoneyEvent(
            event_id="sec_form4:0000789019-26-000109:NASDAQ:MSFT:0",
            source="sec_form4",
            data_origin="curated_snapshot",
            symbol=Symbol(exchange=Exchange.NASDAQ, ticker="MSFT"),
            name_ko="마이크로소프트",
            name_en="Microsoft",
            actor_name="John W. Stanton",
            actor_role="Director",
            action_code="P",
            currency=Currency.USD,
            shares=Decimal("200"),
            price=Decimal("425.00"),
            amount=Decimal("85000.00"),
            ownership_delta_pct=Decimal("1.10"),
            post_transaction_shares=Decimal("18381"),
            trade_date="2026-11-28",
            filed_at_utc=datetime(2026, 12, 1, 21, 20, tzinfo=UTC),
            disclosure_lag_days=3,
            cluster_count=1,
            accession_no="0000789019-26-000109",
            filing_url="https://www.sec.gov/edgar/browse/?CIK=0000789019",
            note="장내 직접 매수 (Form 4 Code P · 스냅샷 예시)",
        ),
    ]
    return compute_cluster_counts(raw_events, window_days=14)


def _filter_form4_events(
    events: list[SmartMoneyEvent],
    *,
    ticker: str | None,
    min_amount_usd: Decimal,
    limit: int,
) -> list[SmartMoneyEvent]:
    ticker_clean = ticker.strip().upper() if ticker else ""
    filtered = [
        ev
        for ev in events
        if (not ticker_clean or ev.symbol.ticker == ticker_clean)
        and (ev.amount is not None and ev.amount >= min_amount_usd)
    ]
    filtered.sort(key=lambda e: e.filed_at_utc, reverse=True)
    return filtered[: max(1, min(limit, 100))]


class SecForm4Tracker:
    """Async SEC EDGAR Form 4 open-market purchase tracker with 6h SQLite cache and fail-soft fallback."""

    def __init__(
        self,
        *,
        store: StateStore | None = None,
        http_client: httpx.AsyncClient | None = None,
        cache_ttl_seconds: int = DEFAULT_CACHE_TTL_SECONDS,
    ) -> None:
        self._store = store
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(headers=_SEC_HEADERS, timeout=15.0)
        self._cache_ttl_seconds = max(0, cache_ttl_seconds)

    async def close(self) -> None:
        """Close owned async HTTP client cleanly (B.3)."""
        if self._owns_client:
            await self._client.aclose()

    async def _fetch_issuer_form4s(
        self,
        *,
        ticker: str,
        cik: str,
        exchange: Exchange,
        issuer_name: str,
        max_filings: int = 8,
    ) -> list[SmartMoneyEvent]:
        sub_url = f"https://data.sec.gov/submissions/CIK{cik}.json"
        sub_resp = await self._client.get(sub_url, headers=_SEC_HEADERS)
        sub_resp.raise_for_status()
        sub_data: Any = sub_resp.json()
        recent = sub_data.get("filings", {}).get("recent", {}) if isinstance(sub_data, dict) else {}
        forms = recent.get("form", [])
        filing_dates = recent.get("filingDate", [])
        acceptance_dts = recent.get("acceptanceDateTime", [])
        accessions = recent.get("accessionNumber", [])
        primary_docs = recent.get("primaryDocument", [])

        cik_int = str(int(cik))
        results: list[SmartMoneyEvent] = []
        scanned = 0
        for idx, form in enumerate(forms):
            if str(form).strip().upper() != "4":
                continue
            if scanned >= max_filings:
                break
            scanned += 1
            if idx >= len(accessions) or idx >= len(primary_docs):
                continue
            acc_no = str(accessions[idx]).strip()
            raw_doc = strip_xslt_prefix(str(primary_docs[idx]))
            if not raw_doc.lower().endswith(".xml"):
                continue
            f_date = str(filing_dates[idx]) if idx < len(filing_dates) else ""
            acc_dt = str(acceptance_dts[idx]) if idx < len(acceptance_dts) else None
            acc_compact = acc_no.replace("-", "")
            xml_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_compact}/{raw_doc}"
            try:
                xml_resp = await self._client.get(xml_url, headers=_SEC_HEADERS)
                xml_resp.raise_for_status()
                parsed = parse_form4_xml(
                    xml_resp.text,
                    ticker=ticker,
                    exchange=exchange,
                    issuer_name=issuer_name,
                    filing_date=f_date,
                    acceptance_dt=acc_dt,
                    accession_no=acc_no,
                    cik=cik,
                    data_origin="live_api",
                )
                results.extend(parsed)
            except (httpx.HTTPError, ET.ParseError, ValueError):
                continue
        return results

    async def list_recent_buys(
        self,
        *,
        ticker: str | None = None,
        min_amount_usd: Decimal = DECIMAL_ZERO,
        refresh: bool = False,
        limit: int = 40,
    ) -> SmartMoneyFeedResponse:
        """Fetch recent SEC Form 4 open-market buys with 6h SQLite cache and curated fallback."""
        now = datetime.now(UTC)
        bounded_limit = max(1, min(limit, 100))
        min_amt = max(DECIMAL_ZERO, min_amount_usd)
        ticker_clean = ticker.strip().upper() if ticker else None

        if self._store is not None and not refresh and self._cache_ttl_seconds > 0:
            cached, newest = await query_smart_money_filings(
                self._store,
                sources=("sec_form4",),
                ticker=ticker_clean,
                min_amount=min_amt,
                max_age_seconds=self._cache_ttl_seconds,
                limit=bounded_limit,
                now_utc=now,
            )
            if cached and newest is not None:
                clustered = compute_cluster_counts(cached, window_days=14)
                return SmartMoneyFeedResponse(
                    source="sec_form4",
                    configured=True,
                    data_origin="sqlite_cache",
                    items=tuple(clustered[:bounded_limit]),
                    total=len(clustered),
                    fetched_at_utc=newest,
                    notice="6시간 SQLite 로컬 캐시에서 불러온 SEC Form 4 장내 매수 공시입니다.",
                )

        targets: list[tuple[str, str, Exchange, str]] = []
        if ticker_clean:
            known = US_FORM4_ISSUERS.get(ticker_clean)
            if known is not None:
                targets.append((ticker_clean, known[0], known[1], known[2]))
        else:
            for tk in _DEFAULT_SCAN_TICKERS:
                cik, ex, issuer = US_FORM4_ISSUERS[tk]
                targets.append((tk, cik, ex, issuer))

        live_events: list[SmartMoneyEvent] = []
        had_success = False
        for tk, cik, ex, issuer in targets:
            try:
                issuer_events = await self._fetch_issuer_form4s(
                    ticker=tk,
                    cik=cik,
                    exchange=ex,
                    issuer_name=issuer,
                )
                had_success = True
                live_events.extend(issuer_events)
            except (httpx.HTTPError, ValueError):
                continue

        if had_success and live_events:
            clustered = compute_cluster_counts(live_events, window_days=14)
            if self._store is not None:
                await upsert_smart_money_filings(
                    self._store,
                    clustered,
                    fetched_at_utc=now,
                )
            filtered = _filter_form4_events(
                clustered,
                ticker=ticker_clean,
                min_amount_usd=min_amt,
                limit=bounded_limit,
            )
            return SmartMoneyFeedResponse(
                source="sec_form4",
                configured=True,
                data_origin="live_api",
                items=tuple(filtered),
                total=len(filtered),
                fetched_at_utc=now,
                notice="SEC EDGAR Form 4 공식 XML에서 장내 직접 매수(Code P)만 필터링했습니다.",
            )

        if had_success and not live_events:
            return SmartMoneyFeedResponse(
                source="sec_form4",
                configured=True,
                data_origin="live_api",
                items=(),
                total=0,
                fetched_at_utc=now,
                notice="최근 공시 중 조건에 맞는 장내 직접 매수(Code P)가 없습니다.",
            )

        # Fail-soft to clearly labeled curated snapshot when SEC EDGAR is unreachable
        fallback_items = _filter_form4_events(
            _curated_form4_snapshot(),
            ticker=ticker_clean,
            min_amount_usd=min_amt,
            limit=bounded_limit,
        )
        return SmartMoneyFeedResponse(
            source="sec_form4",
            configured=True,
            data_origin="curated_snapshot",
            items=tuple(fallback_items),
            total=len(fallback_items),
            fetched_at_utc=now,
            notice="SEC EDGAR 연결이 원활하지 않아 큐레이션된 Form 4 스냅샷 예시를 표시합니다.",
        )
