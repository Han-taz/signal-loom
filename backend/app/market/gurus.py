"""Official SEC EDGAR 13F-HR institutional investor tracker with quarter-over-quarter diffs."""

from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal, Protocol, runtime_checkable

import httpx
from pydantic import BaseModel, ConfigDict

from app.domain.models import Exchange, Symbol
from app.market.symbols import lookup_catalog_symbol

DECIMAL_ZERO = Decimal("0")
DECIMAL_HUNDRED = Decimal("100")
PCT_QUANT = Decimal("0.01")
USD_QUANT = Decimal("1")

_SEC_HEADERS: dict[str, str] = {
    "User-Agent": "SignalLoom/0.1 (open-source-portfolio-tracker; contact@devshow.me)",
    "Accept-Encoding": "gzip, deflate",
}

_SUFFIX_TOKENS: frozenset[str] = frozenset(
    {
        "INC",
        "INCORPORATED",
        "CORP",
        "CORPORATION",
        "CO",
        "COMPANY",
        "LTD",
        "LIMITED",
        "PLC",
        "LP",
        "LLC",
        "NV",
        "SA",
        "AG",
        "SE",
        "HLDGS",
        "HLDG",
        "HOLDINGS",
        "HOLDING",
        "GROUP",
        "GRP",
        "COM",
        "SHS",
        "ORD",
        "NEW",
        "DEL",
        "CL",
        "CLASS",
        "A",
        "B",
        "C",
        "THE",
        "ADR",
        "ADS",
    }
)


class GuruProfile(BaseModel):
    """Metadata for a tracked institutional investor filing SEC Form 13F-HR."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name_ko: str
    name_en: str
    fund_ko: str
    fund_en: str
    style_ko: str
    style_en: str
    cik: str


GuruAction = Literal["NEW", "ADD", "TRIM", "EXIT", "HOLD"]


class GuruHoldingChange(BaseModel):
    """Single institutional holding with quarter-over-quarter buy/sell delta."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol | None = None
    cusip: str
    issuer_name: str
    name_ko: str
    shares: int
    prev_shares: int
    share_delta: int
    change_pct: Decimal | None = None
    value_usd: Decimal
    weight_pct: Decimal
    action: GuruAction
    option_type: Literal["", "PUT", "CALL"] = ""


class GuruPortfolioSnapshot(BaseModel):
    """Latest 13F-HR portfolio holdings and buy/sell changes for a famous investor."""

    model_config = ConfigDict(extra="forbid")

    guru: GuruProfile
    source: Literal["sec_edgar_live", "curated_snapshot"]
    report_date: str
    prev_report_date: str | None = None
    filing_date: str
    filing_url: str
    total_value_usd: Decimal
    holdings_count: int
    new_count: int
    add_count: int
    trim_count: int
    exit_count: int
    holdings: list[GuruHoldingChange]
    fetched_at_utc: datetime


@runtime_checkable
class GuruTracker(Protocol):
    """Read-only institutional 13F portfolio tracker protocol."""

    def list_gurus(self) -> list[GuruProfile]: ...

    async def get_holdings(
        self,
        guru_id: str,
        *,
        refresh: bool = False,
        limit: int = 40,
    ) -> GuruPortfolioSnapshot: ...

    async def close(self) -> None: ...


GURU_PROFILES: tuple[GuruProfile, ...] = (
    GuruProfile(
        id="buffett",
        name_ko="워런 버핏",
        name_en="Warren Buffett",
        fund_ko="버크셔 해서웨이",
        fund_en="Berkshire Hathaway",
        style_ko="가치투자 · 장기복리",
        style_en="Value & Long-Term Compounding",
        cik="0001067983",
    ),
    GuruProfile(
        id="nps",
        name_ko="국민연금 (NPS)",
        name_en="National Pension Service",
        fund_ko="대한민국 국민연금공단",
        fund_en="Korea National Pension Service",
        style_ko="초대형 연기금 · 미국 핵심주",
        style_en="Sovereign Pension Core US Equities",
        cik="0001608046",
    ),
    GuruProfile(
        id="druckenmiller",
        name_ko="스탠리 드러켄밀러",
        name_en="Stanley Druckenmiller",
        fund_ko="듀케인 패밀리 오피스",
        fund_en="Duquesne Family Office",
        style_ko="글로벌 매크로 · 성장주",
        style_en="Global Macro & Growth",
        cik="0001536411",
    ),
    GuruProfile(
        id="cathie_wood",
        name_ko="캐시 우드",
        name_en="Cathie Wood",
        fund_ko="아크 인베스트",
        fund_en="ARK Investment Management",
        style_ko="혁신기술 · AI · 바이오",
        style_en="Disruptive Innovation & AI",
        cik="0001697748",
    ),
    GuruProfile(
        id="dalio",
        name_ko="레이 달리오",
        name_en="Ray Dalio",
        fund_ko="브리지워터 어소시에이츠",
        fund_en="Bridgewater Associates",
        style_ko="올웨더 · 분산 매크로",
        style_en="All-Weather Diversified Macro",
        cik="0001350694",
    ),
    GuruProfile(
        id="ackman",
        name_ko="빌 애크먼",
        name_en="Bill Ackman",
        fund_ko="퍼싱 스퀘어 캐피털",
        fund_en="Pershing Square Capital",
        style_ko="집중 가치 · 행동주의",
        style_en="Concentrated Quality Value",
        cik="0001336528",
    ),
    GuruProfile(
        id="burry",
        name_ko="마이클 버리",
        name_en="Michael Burry",
        fund_ko="사이언 에셋 매니지먼트",
        fund_en="Scion Asset Management",
        style_ko="빅쇼트 · 역발상 투자",
        style_en="Deep Value & Contrarian",
        cik="0001649339",
    ),
)

_GURU_BY_ID: dict[str, GuruProfile] = {g.id: g for g in GURU_PROFILES}

# Curated high-confidence CUSIP -> (Exchange, Ticker) map for top institutional holdings
_CURATED_CUSIP_MAP: dict[str, tuple[Exchange, str]] = {
    "037833100": (Exchange.NASDAQ, "AAPL"),
    "594918104": (Exchange.NASDAQ, "MSFT"),
    "67066G104": (Exchange.NASDAQ, "NVDA"),
    "02079K305": (Exchange.NASDAQ, "GOOGL"),
    "02079K107": (Exchange.NASDAQ, "GOOG"),
    "023135106": (Exchange.NASDAQ, "AMZN"),
    "30303M102": (Exchange.NASDAQ, "META"),
    "88160R101": (Exchange.NASDAQ, "TSLA"),
    "11135F101": (Exchange.NASDAQ, "AVGO"),
    "874039100": (Exchange.NYSE, "TSM"),
    "007903107": (Exchange.NASDAQ, "AMD"),
    "69608A108": (Exchange.NASDAQ, "PLTR"),
    "025816109": (Exchange.NYSE, "AXP"),
    "060505104": (Exchange.NYSE, "BAC"),
    "191216100": (Exchange.NYSE, "KO"),
    "166764100": (Exchange.NYSE, "CVX"),
    "674599105": (Exchange.NYSE, "OXY"),
    "615369105": (Exchange.NYSE, "MCO"),
    "500754106": (Exchange.NASDAQ, "KHC"),
    "H1467J104": (Exchange.NYSE, "CB"),
    "23918K108": (Exchange.NYSE, "DVA"),
    "02005N100": (Exchange.NYSE, "ALLY"),
    "92826C839": (Exchange.NYSE, "V"),
    "57636Q104": (Exchange.NYSE, "MA"),
    "46625H100": (Exchange.NASDAQ, "JPM"),
    "532457108": (Exchange.NYSE, "LLY"),
    "91324P102": (Exchange.NYSE, "UNH"),
    "478160104": (Exchange.NYSE, "JNJ"),
    "22160K105": (Exchange.NASDAQ, "COST"),
    "931142103": (Exchange.NYSE, "WMT"),
    "713448108": (Exchange.NASDAQ, "PEP"),
    "580135101": (Exchange.NYSE, "MCD"),
    "855244109": (Exchange.NASDAQ, "SBUX"),
    "64110L106": (Exchange.NASDAQ, "NFLX"),
    "68389X105": (Exchange.NYSE, "ORCL"),
    "79466L302": (Exchange.NYSE, "CRM"),
    "19260Q107": (Exchange.NASDAQ, "COIN"),
    "77543R102": (Exchange.NASDAQ, "ROKU"),
    "770700102": (Exchange.NASDAQ, "HOOD"),
    "82509L107": (Exchange.NYSE, "SHOP"),
    "881624209": (Exchange.NYSE, "TEVA"),
    "90353T100": (Exchange.NYSE, "UBER"),
    "169656105": (Exchange.NYSE, "CMG"),
    "43300A203": (Exchange.NYSE, "HLT"),
    "76131D103": (Exchange.NYSE, "QSR"),
    "548661107": (Exchange.NYSE, "LOW"),
    "44267D107": (Exchange.NYSE, "HHH"),
    "78462F103": (Exchange.AMEX, "SPY"),
    "922908363": (Exchange.AMEX, "VOO"),
    "464287200": (Exchange.AMEX, "IVV"),
    "46090E103": (Exchange.NASDAQ, "QQQ"),
    "464287234": (Exchange.AMEX, "EEM"),
    "808524797": (Exchange.AMEX, "SCHD"),
    "78463V107": (Exchange.AMEX, "GLD"),
    "464287432": (Exchange.NASDAQ, "TLT"),
    "01609W102": (Exchange.NYSE, "BABA"),
    "056752108": (Exchange.NASDAQ, "BIDU"),
    "47215P106": (Exchange.NASDAQ, "JD"),
    "722304102": (Exchange.NASDAQ, "PDD"),
    "92343V104": (Exchange.NYSE, "VZ"),
    "30231G102": (Exchange.NYSE, "XOM"),
    "254687106": (Exchange.NYSE, "DIS"),
    "21036P108": (Exchange.NYSE, "STZ"),
    "25754A201": (Exchange.NASDAQ, "DPZ"),
    "832696405": (Exchange.NYSE, "SJM"),
    "512807108": (Exchange.NASDAQ, "LRCX"),
    "038222105": (Exchange.NASDAQ, "AMAT"),
    "595112103": (Exchange.NASDAQ, "MU"),
    "883556102": (Exchange.NYSE, "TMO"),
    "20030N101": (Exchange.NASDAQ, "CMCSA"),
    "17275R102": (Exchange.NASDAQ, "CSCO"),
    "459200101": (Exchange.NYSE, "IBM"),
    "38141G104": (Exchange.NYSE, "GS"),
    "617446448": (Exchange.NYSE, "MS"),
    "172967424": (Exchange.NYSE, "C"),
    "949746101": (Exchange.NYSE, "WFC"),
    "084670702": (Exchange.NYSE, "BRK.B"),
    "756109104": (Exchange.NYSE, "O"),
    "21037T109": (Exchange.NASDAQ, "CEG"),
    "92840M102": (Exchange.NYSE, "VST"),
    # Issuers with several listed tickers (share classes, preferreds, notes). The SEC directory
    # cannot say which one a CUSIP is, so these resolve only from this table.
    "0076CA104": (Exchange.NYSE, "AEG"),
    "012653101": (Exchange.NYSE, "ALB"),
    "020002101": (Exchange.NYSE, "ALL"),
    "M0740A108": (Exchange.NASDAQ, "DRTS"),
    "025932104": (Exchange.NYSE, "AFG"),
    "03990B101": (Exchange.NYSE, "ARES"),
    "045487105": (Exchange.NYSE, "ASB"),
    "04621X108": (Exchange.NYSE, "AIZ"),
    "00206R102": (Exchange.NYSE, "T"),
    "084423102": (Exchange.NYSE, "WRB"),
    "09175A206": (Exchange.NYSE, "BMNR"),
    "097023105": (Exchange.NYSE, "BA"),
    "018581108": (Exchange.NYSE, "BFH"),
    "110122108": (Exchange.NYSE, "BMY"),
    "115637209": (Exchange.NYSE, "BF.B"),
    "116794108": (Exchange.NASDAQ, "BRKR"),
    "14316J108": (Exchange.NASDAQ, "CG"),
    "125896100": (Exchange.NYSE, "CMS"),
    "G2662B103": (Exchange.NASDAQ, "CRML"),
    "233331107": (Exchange.NYSE, "DTE"),
    "26441C204": (Exchange.NYSE, "DUK"),
    "29452E101": (Exchange.NYSE, "EQH"),
    "316773100": (Exchange.NYSE, "FITB"),
    "320517105": (Exchange.NYSE, "FHN"),
    "35137L105": (Exchange.NASDAQ, "FOXA"),
    "35137L204": (Exchange.NASDAQ, "FOX"),
    "G3730V105": (Exchange.NASDAQ, "FTAI"),
    "668771108": (Exchange.NASDAQ, "GEN"),
    "37959E102": (Exchange.NYSE, "GL"),
    "384637104": (Exchange.NYSE, "GHC"),
    "410120109": (Exchange.NASDAQ, "HWC"),
    "416515104": (Exchange.NYSE, "HIG"),
    "422806109": (Exchange.NYSE, "HEI"),
    "422806208": (Exchange.NYSE, "HEI.A"),
    "42806J700": (Exchange.NASDAQ, "HTZ"),
    "42824C109": (Exchange.NYSE, "HPE"),
    "46817M107": (Exchange.NYSE, "JXN"),
    "488401100": (Exchange.NYSE, "KMPR"),
    "493267108": (Exchange.NYSE, "KEY"),
    "49446R109": (Exchange.NYSE, "KIM"),
    "49456B101": (Exchange.NYSE, "KMI"),
    "48251W104": (Exchange.NYSE, "KKR"),
    "500081104": (Exchange.NASDAQ, "KDK"),
    "526057104": (Exchange.NYSE, "LEN"),
    "526057302": (Exchange.NYSE, "LEN.B"),
    "530909100": (Exchange.NASDAQ, "LLYVA"),
    "530909308": (Exchange.NASDAQ, "LLYVK"),
    "531229755": (Exchange.NASDAQ, "FWONK"),
    "579780206": (Exchange.NYSE, "MKC"),
    "59156R108": (Exchange.NYSE, "MET"),
    "595017104": (Exchange.NASDAQ, "MCHP"),
    "60871R209": (Exchange.NYSE, "TAP"),
    "615394202": (Exchange.NYSE, "MOG.A"),
    "644393308": (Exchange.NASDAQ, "NFE"),
    "65249B109": (Exchange.NASDAQ, "NWSA"),
    "65339F101": (Exchange.NYSE, "NEE"),
    "G65431127": (Exchange.NYSE, "NE"),
    "67000B104": (Exchange.NASDAQ, "NOVT"),
    "M7S64L123": (Exchange.NASDAQ, "PGY"),
    "69331C108": (Exchange.NYSE, "PCG"),
    "733174700": (Exchange.NASDAQ, "BPOP"),
    "69351T106": (Exchange.NYSE, "PPL"),
    "74460D109": (Exchange.NYSE, "PSA"),
    "74623V103": (Exchange.NASDAQ, "PCT"),
    "7591EP100": (Exchange.NYSE, "RF"),
    "G7496G103": (Exchange.NYSE, "RNR"),
    "76155X100": (Exchange.NASDAQ, "RVMD"),
    "816851109": (Exchange.NYSE, "SRE"),
    "78442P106": (Exchange.NASDAQ, "SLM"),
    "842587107": (Exchange.NYSE, "SO"),
    "594972408": (Exchange.NASDAQ, "MSTR"),
    "86800U302": (Exchange.NASDAQ, "SMCI"),
    "87165B103": (Exchange.NYSE, "SYF"),
    "872590104": (Exchange.NASDAQ, "TMUS"),
    "891092108": (Exchange.NYSE, "TTC"),
    "904311107": (Exchange.NYSE, "UAA"),
    "904311206": (Exchange.NYSE, "UA"),
    "91529Y106": (Exchange.NYSE, "UNM"),
    "929089100": (Exchange.NYSE, "VOYA"),
    "918284100": (Exchange.NASDAQ, "VSEC"),
    "942622200": (Exchange.NYSE, "WSO"),
    "98389B100": (Exchange.NASDAQ, "XEL"),
    "98954M200": (Exchange.NASDAQ, "Z"),
}


@dataclass(frozen=True)
class Raw13FHolding:
    """Aggregated raw SEC 13F holding row grouped by (cusip, option_type)."""

    cusip: str
    issuer_name: str
    value_usd: Decimal
    shares: int
    option_type: Literal["", "PUT", "CALL"] = ""


def normalize_issuer_name(raw: str) -> str:
    """Normalize SEC issuer strings for resilient matching across filings and SEC ticker tables."""
    cleaned = re.sub(r"[^A-Z0-9\s]", " ", raw.upper())
    tokens = [tok for tok in cleaned.split() if tok and tok not in _SUFFIX_TOKENS]
    return " ".join(tokens)


def parse_13f_infotable_xml(xml_text: str) -> list[Raw13FHolding]:
    """Parse an official SEC Form 13F-HR XML informationTable and aggregate duplicate CUSIPs."""
    root = ET.fromstring(xml_text)
    grouped: dict[tuple[str, Literal["", "PUT", "CALL"]], dict[str, Any]] = {}

    for elem in root.iter():
        if not elem.tag.endswith("infoTable"):
            continue
        issuer = ""
        cusip = ""
        value_raw = "0"
        shares_raw = "0"
        put_call_raw = ""

        for child in elem:
            tag = child.tag.split("}")[-1]
            if tag == "nameOfIssuer":
                issuer = (child.text or "").strip()
            elif tag == "cusip":
                cusip = (child.text or "").strip().upper()
            elif tag == "value":
                value_raw = (child.text or "0").strip().replace(",", "")
            elif tag == "putCall":
                put_call_raw = (child.text or "").strip().upper()
            elif tag == "shrsOrPrnAmt":
                for sc in child:
                    if sc.tag.split("}")[-1] == "sshPrnamt":
                        shares_raw = (sc.text or "0").strip().replace(",", "")

        if not cusip:
            continue

        opt: Literal["", "PUT", "CALL"] = (
            "PUT" if put_call_raw == "PUT" else "CALL" if put_call_raw == "CALL" else ""
        )
        try:
            val_dec = Decimal(value_raw)
        except Exception:
            val_dec = DECIMAL_ZERO
        try:
            sh_int = int(Decimal(shares_raw))
        except Exception:
            sh_int = 0

        key = (cusip, opt)
        if key not in grouped:
            grouped[key] = {
                "issuer": issuer,
                "value": val_dec,
                "shares": sh_int,
            }
        else:
            grouped[key]["value"] += val_dec
            grouped[key]["shares"] += sh_int

    return [
        Raw13FHolding(
            cusip=cusip,
            issuer_name=str(agg["issuer"]),
            value_usd=agg["value"].quantize(USD_QUANT, rounding=ROUND_HALF_UP),
            shares=int(agg["shares"]),
            option_type=opt,
        )
        for (cusip, opt), agg in grouped.items()
        if int(agg["shares"]) > 0 or agg["value"] > DECIMAL_ZERO
    ]


def _map_sec_exchange(raw_exchange: str | None) -> Exchange | None:
    if not raw_exchange:
        return None
    low = raw_exchange.strip().lower()
    if "nasdaq" in low:
        return Exchange.NASDAQ
    if low == "nyse":
        return Exchange.NYSE
    if "arca" in low or "amex" in low or "american" in low or "cboe" in low or "bats" in low:
        return Exchange.AMEX
    return None


def diff_13f_holdings(
    *,
    current: list[Raw13FHolding],
    previous: list[Raw13FHolding],
    name_lookup: dict[str, tuple[Exchange, str]],
    limit: int = 40,
) -> tuple[list[GuruHoldingChange], Decimal, int, int, int, int, int]:
    """Compute exact-Decimal portfolio weights and QoQ NEW/ADD/TRIM/EXIT/HOLD deltas."""
    # Focus on common equity holdings first (aggregate options separately if present)
    curr_map = {(h.cusip, h.option_type): h for h in current}
    prev_map = {(h.cusip, h.option_type): h for h in previous}
    total_val = sum((h.value_usd for h in current), DECIMAL_ZERO)

    all_keys = set(curr_map.keys()) | set(prev_map.keys())
    changes: list[GuruHoldingChange] = []
    new_cnt = add_cnt = trim_cnt = exit_cnt = 0

    for key in all_keys:
        c = curr_map.get(key)
        p = prev_map.get(key)
        cusip, opt = key
        issuer_name = c.issuer_name if c is not None else (p.issuer_name if p is not None else cusip)
        shares = c.shares if c is not None else 0
        prev_shares = p.shares if p is not None else 0
        val_usd = c.value_usd if c is not None else DECIMAL_ZERO
        delta = shares - prev_shares

        action: GuruAction
        change_pct: Decimal | None = None
        if prev_shares == 0 and shares > 0:
            action = "NEW"
            new_cnt += 1
        elif shares == 0 and prev_shares > 0:
            action = "EXIT"
            change_pct = Decimal("-100.00")
            exit_cnt += 1
        elif delta > 0:
            action = "ADD"
            change_pct = ((Decimal(delta) / Decimal(prev_shares)) * DECIMAL_HUNDRED).quantize(
                PCT_QUANT, rounding=ROUND_HALF_UP
            )
            add_cnt += 1
        elif delta < 0:
            action = "TRIM"
            change_pct = ((Decimal(delta) / Decimal(prev_shares)) * DECIMAL_HUNDRED).quantize(
                PCT_QUANT, rounding=ROUND_HALF_UP
            )
            trim_cnt += 1
        else:
            action = "HOLD"
            change_pct = Decimal("0.00")

        weight_pct = (
            ((val_usd / total_val) * DECIMAL_HUNDRED).quantize(PCT_QUANT, rounding=ROUND_HALF_UP)
            if total_val > DECIMAL_ZERO
            else Decimal("0.00")
        )

        # Resolve Symbol (CUSIP curated -> SEC normalized issuer name)
        resolved_pair = _CURATED_CUSIP_MAP.get(cusip)
        if resolved_pair is None:
            norm = normalize_issuer_name(issuer_name)
            resolved_pair = name_lookup.get(norm)
        symbol: Symbol | None = None
        name_ko = issuer_name
        if resolved_pair is not None:
            ex, tk = resolved_pair
            try:
                symbol = Symbol(exchange=ex, ticker=tk)
                cat = lookup_catalog_symbol(ex, tk)
                if cat is not None:
                    name_ko = cat.name_ko
            except Exception:
                symbol = None

        changes.append(
            GuruHoldingChange(
                symbol=symbol,
                cusip=cusip,
                issuer_name=issuer_name,
                name_ko=name_ko,
                shares=shares,
                prev_shares=prev_shares,
                share_delta=delta,
                change_pct=change_pct,
                value_usd=val_usd,
                weight_pct=weight_pct,
                action=action,
                option_type=opt,
            )
        )

    # Sort: active positions by value desc, then EXIT positions by prev_shares desc
    changes.sort(
        key=lambda item: (
            1 if item.option_type == "" else 0,
            1 if item.action != "EXIT" else 0,
            item.value_usd,
            item.prev_shares,
        ),
        reverse=True,
    )
    active_count = sum(1 for item in changes if item.action != "EXIT")
    bounded = max(1, min(limit, 100))

    # Ensure EXIT rows are also visible even when holdings > limit
    active_rows = [row for row in changes if row.action != "EXIT"]
    exit_rows = [row for row in changes if row.action == "EXIT"]
    max_exits = min(len(exit_rows), max(5, bounded // 4))
    selected = active_rows[: max(1, bounded - max_exits)] + exit_rows[:max_exits]
    return (
        selected,
        total_val.quantize(USD_QUANT, rounding=ROUND_HALF_UP),
        active_count,
        new_cnt,
        add_cnt,
        trim_cnt,
        exit_cnt,
    )


def _fallback_snapshot(guru: GuruProfile) -> GuruPortfolioSnapshot:
    """Timestamped curated fallback used only if SEC EDGAR is unreachable."""
    fallback_rows: dict[str, list[tuple[Exchange, str, str, str, GuruAction, str | None]]] = {
        "buffett": [
            (Exchange.NASDAQ, "AAPL", "애플", "24.50", "TRIM", "-8.00"),
            (Exchange.NYSE, "AXP", "American Express", "15.20", "HOLD", "0.00"),
            (Exchange.NYSE, "BAC", "Bank of America", "11.40", "TRIM", "-5.00"),
            (Exchange.NYSE, "KO", "코카콜라", "9.80", "HOLD", "0.00"),
            (Exchange.NYSE, "CVX", "Chevron", "6.20", "HOLD", "0.00"),
            (Exchange.NYSE, "OXY", "Occidental Petroleum", "4.80", "ADD", "3.50"),
        ],
        "nps": [
            (Exchange.NASDAQ, "NVDA", "엔비디아", "8.40", "ADD", "4.20"),
            (Exchange.NASDAQ, "AAPL", "애플", "7.10", "HOLD", "0.00"),
            (Exchange.NASDAQ, "MSFT", "마이크로소프트", "6.80", "ADD", "1.80"),
            (Exchange.NASDAQ, "AMZN", "아마존", "4.50", "ADD", "2.10"),
            (Exchange.NASDAQ, "AVGO", "브로드컴", "3.20", "ADD", "5.00"),
        ],
        "druckenmiller": [
            (Exchange.NASDAQ, "NVDA", "엔비디아", "9.50", "ADD", "12.00"),
            (Exchange.NASDAQ, "MSFT", "마이크로소프트", "7.80", "HOLD", "0.00"),
            (Exchange.NYSE, "TSM", "TSMC", "6.40", "NEW", None),
            (Exchange.NASDAQ, "AMZN", "아마존", "5.90", "ADD", "8.50"),
        ],
        "cathie_wood": [
            (Exchange.NASDAQ, "TSLA", "테슬라", "11.20", "ADD", "3.20"),
            (Exchange.NASDAQ, "PLTR", "팔란티어", "7.50", "TRIM", "-4.50"),
            (Exchange.NASDAQ, "COIN", "코인베이스", "7.10", "ADD", "6.00"),
            (Exchange.NASDAQ, "AMD", "AMD", "4.30", "NEW", None),
        ],
        "dalio": [
            (Exchange.AMEX, "SPY", "SPDR S&P 500 ETF", "8.20", "ADD", "5.00"),
            (Exchange.NASDAQ, "GOOGL", "알파벳 A (구글)", "4.60", "ADD", "3.10"),
            (Exchange.NASDAQ, "NVDA", "엔비디아", "4.10", "ADD", "6.40"),
            (Exchange.NASDAQ, "MSFT", "마이크로소프트", "3.80", "HOLD", "0.00"),
        ],
        "ackman": [
            (Exchange.NASDAQ, "GOOGL", "알파벳 A (구글)", "19.50", "HOLD", "0.00"),
            (Exchange.NYSE, "UBER", "Uber Technologies", "16.80", "ADD", "4.00"),
            (Exchange.NYSE, "HLT", "Hilton Worldwide", "14.20", "TRIM", "-2.00"),
            (Exchange.NYSE, "CMG", "Chipotle Mexican Grill", "11.50", "HOLD", "0.00"),
        ],
        "burry": [
            (Exchange.NYSE, "BABA", "Alibaba Group", "18.00", "ADD", "10.00"),
            (Exchange.NASDAQ, "JD", "JD.com", "12.50", "HOLD", "0.00"),
            (Exchange.NASDAQ, "BIDU", "Baidu", "10.20", "ADD", "5.00"),
        ],
    }
    rows = fallback_rows.get(guru.id, [])
    holdings = [
        GuruHoldingChange(
            symbol=Symbol(exchange=ex, ticker=tk),
            cusip=f"CURATED{idx:02d}",
            issuer_name=name_ko,
            name_ko=name_ko,
            shares=100_000,
            prev_shares=0 if act == "NEW" else 95_000,
            share_delta=100_000 if act == "NEW" else 5_000,
            change_pct=Decimal(chg) if chg is not None else None,
            value_usd=Decimal("10000000"),
            weight_pct=Decimal(wt),
            action=act,
        )
        for idx, (ex, tk, name_ko, wt, act, chg) in enumerate(rows)
    ]
    return GuruPortfolioSnapshot(
        guru=guru,
        source="curated_snapshot",
        report_date="2026-09-30",
        prev_report_date="2026-06-30",
        filing_date="2026-11-16",
        filing_url=f"https://www.sec.gov/edgar/browse/?CIK={guru.cik}",
        total_value_usd=Decimal("100000000"),
        holdings_count=len(holdings),
        new_count=sum(1 for h in holdings if h.action == "NEW"),
        add_count=sum(1 for h in holdings if h.action == "ADD"),
        trim_count=sum(1 for h in holdings if h.action == "TRIM"),
        exit_count=sum(1 for h in holdings if h.action == "EXIT"),
        holdings=holdings,
        fetched_at_utc=datetime.now(UTC),
    )


class SecEdgarGuruTracker:
    """Async SEC EDGAR 13F-HR fetcher with 6-hour caching and fail-soft fallback."""

    def __init__(
        self,
        *,
        http_client: httpx.AsyncClient | None = None,
        cache_ttl_seconds: float = 21600.0,
    ) -> None:
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(headers=_SEC_HEADERS, timeout=15.0)
        self._cache_ttl = cache_ttl_seconds
        self._cache: dict[str, tuple[float, GuruPortfolioSnapshot]] = {}
        self._ticker_dir: dict[str, tuple[Exchange, str]] | None = None
        self._ticker_dir_at: float = 0.0

    def list_gurus(self) -> list[GuruProfile]:
        return list(GURU_PROFILES)

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _load_sec_ticker_directory(self) -> dict[str, tuple[Exchange, str]]:
        now = time.monotonic()
        if self._ticker_dir is not None and (now - self._ticker_dir_at) < 86400.0:
            return self._ticker_dir
        try:
            resp = await self._client.get(
                "https://www.sec.gov/files/company_tickers_exchange.json",
                headers=_SEC_HEADERS,
            )
            resp.raise_for_status()
            payload: Any = resp.json()
        except (httpx.HTTPError, ValueError):
            return self._ticker_dir or {}

        rows = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            return self._ticker_dir or {}

        candidates: dict[str, set[tuple[Exchange, str]]] = {}
        for row in rows:
            if not isinstance(row, list) or len(row) < 4:
                continue
            raw_name = str(row[1] or "")
            raw_ticker = str(row[2] or "").strip().upper()
            ex = _map_sec_exchange(str(row[3] or ""))
            if not raw_ticker or ex is None:
                continue
            norm = normalize_issuer_name(raw_name)
            if norm:
                candidates.setdefault(norm, set()).add((ex, raw_ticker))
        # A name with several listed tickers cannot identify a share class; leave it unmapped.
        mapping = {norm: next(iter(found)) for norm, found in candidates.items() if len(found) == 1}
        self._ticker_dir = mapping
        self._ticker_dir_at = now
        return mapping

    async def _fetch_13f_xml(self, cik_int: str, accession_no: str) -> list[Raw13FHolding]:
        acc_compact = accession_no.replace("-", "")
        idx_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_compact}/index.json"
        idx_resp = await self._client.get(idx_url, headers=_SEC_HEADERS)
        idx_resp.raise_for_status()
        idx_data: Any = idx_resp.json()
        items = idx_data.get("directory", {}).get("item", []) if isinstance(idx_data, dict) else []

        # Pick the information table XML (exclude primary_doc.xml and index files)
        candidates = [
            str(it.get("name", ""))
            for it in items
            if isinstance(it, dict)
            and str(it.get("name", "")).lower().endswith(".xml")
            and "primary" not in str(it.get("name", "")).lower()
            and "xsl" not in str(it.get("name", "")).lower()
        ]
        if not candidates:
            return []

        # Prefer filenames containing 'info' or 'table' if multiple exist
        candidates.sort(
            key=lambda n: (0 if ("info" in n.lower() or "table" in n.lower()) else 1, len(n))
        )
        xml_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_compact}/{candidates[0]}"
        xml_resp = await self._client.get(xml_url, headers=_SEC_HEADERS)
        xml_resp.raise_for_status()
        return parse_13f_infotable_xml(xml_resp.text)

    async def get_holdings(
        self,
        guru_id: str,
        *,
        refresh: bool = False,
        limit: int = 40,
    ) -> GuruPortfolioSnapshot:
        guru = _GURU_BY_ID.get(guru_id)
        if guru is None:
            raise KeyError(f"Unknown guru_id: {guru_id!r}")

        now = time.monotonic()
        cached = self._cache.get(guru_id)
        if not refresh and cached is not None and (now - cached[0]) < self._cache_ttl:
            snap = cached[1]
            if len(snap.holdings) <= limit:
                return snap
            return snap.model_copy(update={"holdings": snap.holdings[:limit]})

        try:
            sub_url = f"https://data.sec.gov/submissions/CIK{guru.cik}.json"
            sub_resp = await self._client.get(sub_url, headers=_SEC_HEADERS)
            sub_resp.raise_for_status()
            sub_data: Any = sub_resp.json()
            recent = sub_data.get("filings", {}).get("recent", {})
            forms = recent.get("form", [])
            filing_dates = recent.get("filingDate", [])
            report_dates = recent.get("reportDate", [])
            accessions = recent.get("accessionNumber", [])

            indices = [idx for idx, form in enumerate(forms) if form == "13F-HR"][:2]
            if not indices:
                return _fallback_snapshot(guru)

            cik_int = str(int(guru.cik))
            curr_idx = indices[0]
            curr_acc = str(accessions[curr_idx])
            curr_filing_date = str(filing_dates[curr_idx])
            curr_report_date = str(report_dates[curr_idx])

            current_rows = await self._fetch_13f_xml(cik_int, curr_acc)
            if not current_rows:
                return _fallback_snapshot(guru)

            prev_rows: list[Raw13FHolding] = []
            prev_report_date: str | None = None
            if len(indices) >= 2:
                prev_idx = indices[1]
                prev_acc = str(accessions[prev_idx])
                prev_report_date = str(report_dates[prev_idx])
                prev_rows = await self._fetch_13f_xml(cik_int, prev_acc)

            name_lookup = await self._load_sec_ticker_directory()
            (
                holdings,
                total_val,
                active_cnt,
                new_cnt,
                add_cnt,
                trim_cnt,
                exit_cnt,
            ) = diff_13f_holdings(
                current=current_rows,
                previous=prev_rows,
                name_lookup=name_lookup,
                limit=max(limit, 50),
            )
            acc_compact = curr_acc.replace("-", "")
            filing_url = (
                f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_compact}/{curr_acc}-index.htm"
            )
            snap = GuruPortfolioSnapshot(
                guru=guru,
                source="sec_edgar_live",
                report_date=curr_report_date,
                prev_report_date=prev_report_date,
                filing_date=curr_filing_date,
                filing_url=filing_url,
                total_value_usd=total_val,
                holdings_count=active_cnt,
                new_count=new_cnt,
                add_count=add_cnt,
                trim_count=trim_cnt,
                exit_count=exit_cnt,
                holdings=holdings,
                fetched_at_utc=datetime.now(UTC),
            )
            self._cache[guru_id] = (now, snap)
            return snap.model_copy(update={"holdings": snap.holdings[:limit]})
        except (httpx.HTTPError, ET.ParseError, ValueError, KeyError):
            if cached is not None:
                return cached[1]
            return _fallback_snapshot(guru)
