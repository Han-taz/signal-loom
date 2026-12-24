"""Curated KR/US stock & ETF catalog with Korean chosung and natural-language search."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from app.domain.models import Currency, Exchange, Symbol

_CHOSUNG_LIST: tuple[str, ...] = (
    "ㄱ",
    "ㄲ",
    "ㄴ",
    "ㄷ",
    "ㄸ",
    "ㄹ",
    "ㅁ",
    "ㅂ",
    "ㅃ",
    "ㅅ",
    "ㅆ",
    "ㅇ",
    "ㅈ",
    "ㅉ",
    "ㅊ",
    "ㅋ",
    "ㅌ",
    "ㅍ",
    "ㅎ",
)
_CHOSUNG_SET: frozenset[str] = frozenset(_CHOSUNG_LIST)
_KRX_TICKER_RE = re.compile(r"^\d{6}$")
_US_TICKER_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")

_KR_HINTS: frozenset[str] = frozenset({"한국", "국내", "국장", "코스피", "코스닥", "krx", "원화", "korea", "kr"})
_US_HINTS: frozenset[str] = frozenset({"미국", "미장", "나스닥", "뉴욕", "서학", "달러", "us", "usa", "nasdaq", "nyse", "amex"})
_ETF_HINTS: frozenset[str] = frozenset({"etf", "지수", "인덱스", "펀드", "상장지수"})


class SymbolSearchItem(BaseModel):
    """Single stock or ETF candidate returned by symbol search."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: Symbol
    name_ko: str
    name_en: str
    sector_ko: str = ""
    sector_en: str = ""
    asset_type: Literal["stock", "etf"] = "stock"
    source: Literal["catalog", "ai"] = "catalog"
    reason: str = ""


class SymbolSearchResponse(BaseModel):
    """Response payload for natural-language symbol search with pagination metadata."""

    model_config = ConfigDict(extra="forbid")

    query: str
    items: list[SymbolSearchItem]
    total: int = 0
    offset: int = 0
    has_more: bool = False
    ai_used: bool = False


@dataclass(frozen=True)
class _CatalogEntry:
    exchange: Exchange
    ticker: str
    name_ko: str
    name_en: str
    sector_ko: str
    sector_en: str
    asset_type: Literal["stock", "etf"] = "stock"
    aliases: tuple[str, ...] = ()
    popular_rank: int = 999

    def to_item(self, *, reason: str = "") -> SymbolSearchItem:
        return SymbolSearchItem(
            symbol=Symbol(exchange=self.exchange, ticker=self.ticker),
            name_ko=self.name_ko,
            name_en=self.name_en,
            sector_ko=self.sector_ko,
            sector_en=self.sector_en,
            asset_type=self.asset_type,
            source="catalog",
            reason=reason,
        )


def _k(
    ticker: str,
    name_ko: str,
    name_en: str,
    sector_ko: str,
    sector_en: str,
    aliases: tuple[str, ...] = (),
    asset_type: Literal["stock", "etf"] = "stock",
    popular_rank: int = 999,
) -> _CatalogEntry:
    return _CatalogEntry(
        exchange=Exchange.KRX,
        ticker=ticker,
        name_ko=name_ko,
        name_en=name_en,
        sector_ko=sector_ko,
        sector_en=sector_en,
        asset_type=asset_type,
        aliases=aliases,
        popular_rank=popular_rank,
    )


def _u(
    exchange: Exchange,
    ticker: str,
    name_ko: str,
    name_en: str,
    sector_ko: str,
    sector_en: str,
    aliases: tuple[str, ...] = (),
    asset_type: Literal["stock", "etf"] = "stock",
    popular_rank: int = 999,
) -> _CatalogEntry:
    return _CatalogEntry(
        exchange=exchange,
        ticker=ticker,
        name_ko=name_ko,
        name_en=name_en,
        sector_ko=sector_ko,
        sector_en=sector_en,
        asset_type=asset_type,
        aliases=aliases,
        popular_rank=popular_rank,
    )


SYMBOL_CATALOG: tuple[_CatalogEntry, ...] = (
    # --- KRX Major Stocks ---
    _k("005930", "삼성전자", "Samsung Electronics", "반도체 · IT", "Semiconductors", ("삼전", "삼성", "갤럭시", "메모리", "HBM", "반도체 대장주", "파운드리"), popular_rank=1),
    _k("005935", "삼성전자우", "Samsung Electronics Pref", "반도체 · 배당", "Semiconductors Pref", ("삼전우", "삼성전자 우선주", "배당")),
    _k("000660", "SK하이닉스", "SK Hynix", "반도체 · HBM", "Semiconductors", ("하닉", "하이닉스", "에스케이하이닉스", "HBM", "AI 반도체", "메모리"), popular_rank=2),
    _k("373220", "LG에너지솔루션", "LG Energy Solution", "2차전지 · 배터리", "EV Batteries", ("엘지엔솔", "엘엔솔", "LG엔솔", "배터리", "전기차")),
    _k("207940", "삼성바이오로직스", "Samsung Biologics", "바이오 · 의약품", "Biologics", ("삼바", "바이오", "위탁생산", "CDMO")),
    _k("005380", "현대차", "Hyundai Motor", "자동차 · 모빌리티", "Automobiles", ("현차", "현대자동차", "전기차", "자율주행", "로보틱스"), popular_rank=5),
    _k("000270", "기아", "Kia", "자동차 · 모빌리티", "Automobiles", ("기아차", "기아자동차", "전기차", "배당")),
    _k("068270", "셀트리온", "Celltrion", "바이오 · 제약", "Biopharma", ("바이오", "바이오시밀러", "제약")),
    _k("105560", "KB금융", "KB Financial Group", "금융 · 은행 · 배당", "Banking", ("국민은행", "은행주", "밸류업", "배당주")),
    _k("055550", "신한지주", "Shinhan Financial", "금융 · 은행 · 배당", "Banking", ("신한은행", "은행주", "밸류업", "배당주")),
    _k("086790", "하나금융지주", "Hana Financial Group", "금융 · 은행 · 배당", "Banking", ("하나은행", "은행주", "밸류업", "배당")),
    _k("316140", "우리금융지주", "Woori Financial Group", "금융 · 은행 · 배당", "Banking", ("우리은행", "은행주", "고배당")),
    _k("138040", "메리츠금융지주", "Meritz Financial Group", "금융 · 밸류업", "Financials", ("메리츠", "밸류업", "주주환원")),
    _k("035420", "NAVER", "Naver", "인터넷 · 플랫폼 · AI", "Internet & AI", ("네이버", "검색", "하이퍼클로바", "웹툰", "플랫폼"), popular_rank=9),
    _k("035720", "카카오", "Kakao", "인터넷 · 플랫폼", "Internet", ("카카오톡", "카톡", "플랫폼", "IT")),
    _k("323410", "카카오뱅크", "KakaoBank", "인터넷은행 · 금융", "Digital Banking", ("카뱅", "은행")),
    _k("377300", "카카오페이", "KakaoPay", "핀테크 · 결제", "Fintech", ("카페이", "간편결제")),
    _k("005490", "POSCO홀딩스", "POSCO Holdings", "철강 · 2차전지 소재", "Steel & Materials", ("포스코", "포스코홀딩스", "리튬", "철강", "배터리 소재")),
    _k("003670", "포스코퓨처엠", "POSCO Future M", "2차전지 소재", "Battery Materials", ("양극재", "음극재", "배터리")),
    _k("006400", "삼성SDI", "Samsung SDI", "2차전지 · 배터리", "Batteries", ("삼성에스디아이", "전고체", "배터리", "전기차")),
    _k("051910", "LG화학", "LG Chem", "화학 · 2차전지", "Chemicals", ("엘지화학", "양극재", "화학")),
    _k("028260", "삼성물산", "Samsung C&T", "건설 · 상사 · 지주", "Conglomerate", ("물산", "삼성 지주")),
    _k("012330", "현대모비스", "Hyundai Mobis", "자동차 부품", "Auto Parts", ("모비스", "전장", "자율주행")),
    _k("066570", "LG전자", "LG Electronics", "가전 · 전장", "Consumer Electronics", ("엘지전자", "가전", "냉난방공조", "HVAC")),
    _k("032830", "삼성생명", "Samsung Life Insurance", "보험 · 금융", "Insurance", ("생명보험", "밸류업")),
    _k("000810", "삼성화재", "Samsung Fire & Marine", "손해보험 · 배당", "Insurance", ("화재보험", "배당")),
    _k("012450", "한화에어로스페이스", "Hanwha Aerospace", "방산 · 우주항공", "Defense & Aerospace", ("한화에어로", "방산", "방산주", "방산 대장주", "K9", "자주포", "우주", "항공엔진"), popular_rank=10),
    _k("064350", "현대로템", "Hyundai Rotem", "방산 · 철도", "Defense & Rail", ("로템", "K2", "전차", "탱크", "방산주")),
    _k("079550", "LIG넥스원", "LIG Nex1", "방산 · 유도무기", "Defense", ("엘아이지넥스원", "천궁", "미사일", "방산주")),
    _k("047810", "한국항공우주", "Korea Aerospace Industries", "방산 · 항공우주", "Aerospace", ("KAI", "카이", "KF-21", "전투기", "우주")),
    _k("042660", "한화오션", "Hanwha Ocean", "조선 · 해양방산", "Shipbuilding", ("대우조선", "조선주", "잠수함", "함정", "LNG선")),
    _k("329180", "HD현대중공업", "HD Hyundai Heavy Industries", "조선 · 해양", "Shipbuilding", ("현대중공업", "조선주", "조선 대장주", "LNG선", "함정")),
    _k("009540", "HD한국조선해양", "HD Korea Shipbuilding", "조선 · 지주", "Shipbuilding", ("한국조선해양", "조선주")),
    _k("010140", "삼성중공업", "Samsung Heavy Industries", "조선 · 해양플랜트", "Shipbuilding", ("삼중", "조선주", "FLNG")),
    _k("267260", "HD현대일렉트릭", "HD Hyundai Electric", "전력기기 · 변압기", "Power Equipment", ("현대일렉트릭", "변압기", "AI 데이터센터 전력", "전력인프라")),
    _k("298040", "효성중공업", "Hyosung Heavy Industries", "전력기기 · 변압기", "Power Equipment", ("변압기", "전력기기", "수소")),
    _k("010120", "LS ELECTRIC", "LS Electric", "전력기기 · 자동화", "Power Equipment", ("LS일렉트릭", "엘에스일렉트릭", "변압기", "배전반")),
    _k("034020", "두산에너빌리티", "Doosan Enerbility", "원전 · 발전설비", "Nuclear & Power", ("두산중공업", "원자력", "SMR", "소형모듈원전", "가스터빈")),
    _k("015760", "한국전력", "KEPCO", "유틸리티 · 전력", "Utilities", ("한전", "전기", "원전")),
    _k("259960", "크래프톤", "Krafton", "게임", "Gaming", ("배틀그라운드", "배그", "PUBG", "게임주")),
    _k("036570", "엔씨소프트", "NCSoft", "게임", "Gaming", ("엔씨", "리니지", "게임주")),
    _k("251270", "넷마블", "Netmarble", "게임", "Gaming", ("게임주",)),
    _k("352820", "하이브", "HYBE", "엔터테인먼트 · K팝", "Entertainment", ("방탄소년단", "BTS", "엔터주", "K팝")),
    _k("035900", "JYP Ent.", "JYP Entertainment", "엔터테인먼트 · K팝", "Entertainment", ("제이와이피", "JYP", "엔터주", "트와이스", "스트레이키즈")),
    _k("041510", "에스엠", "SM Entertainment", "엔터테인먼트 · K팝", "Entertainment", ("SM", "엔터주", "에스파")),
    _k("122870", "와이지엔터테인먼트", "YG Entertainment", "엔터테인먼트 · K팝", "Entertainment", ("YG", "블랙핑크", "엔터주")),
    _k("196170", "알테오젠", "Alteogen", "바이오 · 코스닥", "Biotech", ("코스닥 대장주", "피하주사", "SC제형", "바이오")),
    _k("247540", "에코프로비엠", "EcoPro BM", "2차전지 · 코스닥", "Battery Materials", ("에코프로", "양극재", "코스닥")),
    _k("086520", "에코프로", "EcoPro", "2차전지 · 코스닥", "Battery Materials", ("2차전지", "배터리", "코스닥")),
    _k("028300", "HLB", "HLB", "바이오 · 코스닥", "Biotech", ("에이치엘비", "리보세라닙", "간암", "바이오")),
    _k("058470", "리노공업", "Leeno Industrial", "반도체 소부장 · 코스닥", "Semiconductor Parts", ("리노핀", "테스트소켓", "반도체")),
    _k("042700", "한미반도체", "Hanmi Semiconductor", "반도체 장비 · HBM", "Semiconductor Equipment", ("TC본더", "HBM 장비", "반도체 장비")),
    _k("007660", "이수페타시스", "ISU Petasys", "반도체 기판 · AI", "PCB & AI", ("MLB", "인쇄회로기판", "AI 기판")),
    _k("003230", "삼양식품", "Samyang Foods", "식품 · K푸드", "Food & Beverage", ("불닭", "불닭볶음면", "라면", "K푸드")),
    _k("004370", "농심", "Nongshim", "식품 · K푸드", "Food & Beverage", ("신라면", "라면", "식품")),
    _k("097950", "CJ제일제당", "CJ CheilJedang", "식품 · 바이오", "Food & Bio", ("비비고", "만두", "제일제당")),
    _k("090430", "아모레퍼시픽", "Amorepacific", "화장품 · K뷰티", "Cosmetics", ("화장품", "설화수", "K뷰티")),
    _k("278470", "에이피알", "APR", "화장품 · 뷰티디바이스", "Beauty Tech", ("메디큐브", "화장품", "K뷰티")),
    _k("000100", "유한양행", "Yuhan", "제약 · 바이오", "Pharma", ("렉라자", "폐암", "제약")),
    _k("017670", "SK텔레콤", "SK Telecom", "통신 · 배당", "Telecom", ("SKT", "통신주", "고배당", "AI 데이터센터")),
    _k("030200", "KT", "KT", "통신 · 배당", "Telecom", ("케이티", "통신주", "배당")),
    _k("032640", "LG유플러스", "LG Uplus", "통신 · 배당", "Telecom", ("유플러스", "통신주", "배당")),
    _k("003490", "대한항공", "Korean Air", "항공 · 여행", "Airlines", ("항공주", "여행")),
    _k("011200", "HMM", "HMM", "해운 · 물류", "Shipping", ("현대상선", "해운주", "컨테이너")),
    _k("010130", "고려아연", "Korea Zinc", "비철금속 · 2차전지", "Metals", ("아연", "제련")),
    _k("096770", "SK이노베이션", "SK Innovation", "에너지 · 배터리", "Energy", ("SK온", "정유", "배터리")),
    _k("010950", "S-Oil", "S-Oil", "정유 · 배당", "Oil & Refining", ("에쓰오일", "에스오일", "정유", "배당")),
    _k("033780", "KT&G", "KT&G", "필수소비재 · 배당", "Consumer Staples", ("케이티앤지", "담배", "고배당", "배당주")),
    _k("088980", "맥쿼리인프라", "Macquarie Korea Infra", "인프라 · 고배당", "Infrastructure", ("맥쿼리", "배당주", "고배당", "도로", "인프라")),
    _k("277810", "레인보우로보틱스", "Rainbow Robotics", "로봇 · 코스닥", "Robotics", ("로봇", "협동로봇", "삼성 로봇")),
    # --- KRX Popular ETFs ---
    _k("069500", "KODEX 200", "KODEX 200 ETF", "국내 지수 ETF", "Korea Index ETF", ("코스피200", "코덱스200", "코스피", "국내 대표 ETF"), asset_type="etf", popular_rank=12),
    _k("122630", "KODEX 레버리지", "KODEX Leverage ETF", "국내 레버리지 ETF", "Korea 2x ETF", ("코덱스 레버리지", "코스피 2배"), asset_type="etf"),
    _k("252670", "KODEX 200선물인버스2X", "KODEX 200 Futures Inverse 2X", "국내 인버스 ETF", "Korea -2x ETF", ("곱버스", "인버스", "하락 베팅"), asset_type="etf"),
    _k("360750", "TIGER 미국S&P500", "TIGER US S&P500 ETF", "미국 지수 ETF (국내상장)", "US S&P500 KRX ETF", ("타이거 에스앤피500", "미국 S&P500", "S&P500", "에스앤피", "연금저축"), asset_type="etf", popular_rank=11),
    _k("379800", "KODEX 미국S&P500", "KODEX US S&P500 ETF", "미국 지수 ETF (국내상장)", "US S&P500 KRX ETF", ("코덱스 에스앤피500", "미국 S&P500", "S&P500"), asset_type="etf"),
    _k("133690", "TIGER 미국나스닥100", "TIGER US Nasdaq 100 ETF", "미국 기술주 ETF (국내상장)", "US Nasdaq 100 KRX ETF", ("타이거 나스닥100", "나스닥100", "나스닥"), asset_type="etf"),
    _k("381170", "TIGER 미국테크TOP10 INDXX", "TIGER US Tech TOP10 ETF", "미국 빅테크 ETF (국내상장)", "US Big Tech KRX ETF", ("미국 빅테크", "테크탑10", "매그니피센트7"), asset_type="etf"),
    _k("381180", "TIGER 미국필라델피아반도체나스닥", "TIGER US PHLX Semiconductor ETF", "미국 반도체 ETF (국내상장)", "US Semi KRX ETF", ("필라델피아 반도체", "미국 반도체 ETF", "SOX"), asset_type="etf"),
    _k("458730", "TIGER 미국배당다우존스", "TIGER US Dividend Dow Jones ETF", "미국 배당 ETF (국내상장)", "US Dividend KRX ETF", ("한국판 SCHD", "타미당", "월배당", "배당 ETF"), asset_type="etf"),
    _k("446720", "SOL 미국배당다우존스", "SOL US Dividend Dow Jones ETF", "미국 배당 ETF (국내상장)", "US Dividend KRX ETF", ("한국판 SCHD", "솔미당", "월배당", "배당 ETF"), asset_type="etf"),
    _k("305720", "KODEX 2차전지산업", "KODEX Secondary Battery ETF", "2차전지 ETF", "Battery KRX ETF", ("배터리 ETF", "2차전지 ETF"), asset_type="etf"),
    _k("411060", "ACE KRX금현물", "ACE KRX Gold Spot ETF", "금 현물 ETF", "Gold Spot ETF", ("금투자", "금현물", "안전자산", "골드"), asset_type="etf"),
    # --- US Major Stocks (NASDAQ / NYSE / AMEX) ---
    _u(Exchange.NASDAQ, "NVDA", "엔비디아", "NVIDIA", "AI · 반도체", "AI & Semiconductors", ("엔비", "엔비디아", "GPU", "AI 반도체", "인공지능 대장주", "젠슨황", "빅테크"), popular_rank=3),
    _u(Exchange.NASDAQ, "AAPL", "애플", "Apple", "빅테크 · 스마트폰", "Big Tech", ("아이폰", "맥북", "빅테크", "매그니피센트7"), popular_rank=4),
    _u(Exchange.NASDAQ, "MSFT", "마이크로소프트", "Microsoft", "빅테크 · AI · 클라우드", "Big Tech & Cloud", ("마소", "윈도우", "애저", "오픈AI", "챗GPT", "코파일럿", "빅테크"), popular_rank=6),
    _u(Exchange.NASDAQ, "TSLA", "테슬라", "Tesla", "전기차 · 자율주행 · 로봇", "EV & Autonomy", ("일론머스크", "전기차", "자율주행", "로보택시", "옵티머스", "빅테크"), popular_rank=7),
    _u(Exchange.NASDAQ, "GOOGL", "알파벳 A (구글)", "Alphabet Inc. Class A", "빅테크 · 검색 · AI", "Big Tech & AI", ("구글", "알파벳", "유튜브", "제미나이", "웨이모", "빅테크")),
    _u(Exchange.NASDAQ, "AMZN", "아마존", "Amazon", "빅테크 · 이커머스 · 클라우드", "E-Commerce & Cloud", ("AWS", "클라우드", "이커머스", "빅테크")),
    _u(Exchange.NASDAQ, "META", "메타 플랫폼스", "Meta Platforms", "빅테크 · SNS · AI", "Social & AI", ("페이스북", "인스타그램", "인스타", "라마", "저커버그", "빅테크")),
    _u(Exchange.NASDAQ, "AVGO", "브로드컴", "Broadcom", "AI · 반도체 · 네트워크", "Semiconductors", ("커스텀칩", "ASIC", "AI 반도체", "배당성장")),
    _u(Exchange.NYSE, "TSM", "TSMC", "Taiwan Semiconductor", "반도체 · 파운드리", "Foundry", ("티에스엠씨", "대만반도체", "파운드리", "AI 반도체")),
    _u(Exchange.NASDAQ, "AMD", "AMD", "Advanced Micro Devices", "반도체 · AI", "Semiconductors", ("에이엠디", "리사수", "GPU", "CPU", "AI 반도체")),
    _u(Exchange.NASDAQ, "INTC", "인텔", "Intel", "반도체", "Semiconductors", ("CPU", "파운드리")),
    _u(Exchange.NASDAQ, "QCOM", "퀄컴", "Qualcomm", "반도체 · 모바일", "Semiconductors", ("스냅드래곤", "온디바이스 AI")),
    _u(Exchange.NASDAQ, "MU", "마이크론 테크놀로지", "Micron Technology", "반도체 · 메모리", "Memory", ("마이크론", "HBM", "DRAM", "메모리")),
    _u(Exchange.NASDAQ, "ASML", "ASML 홀딩", "ASML Holding", "반도체 장비", "Semiconductor Equipment", ("노광장비", "EUV", "반도체 장비")),
    _u(Exchange.NASDAQ, "ARM", "ARM 홀딩스", "Arm Holdings", "반도체 설계 · AI", "Chip Architecture", ("암", "반도체 설계")),
    _u(Exchange.NASDAQ, "PLTR", "팔란티어", "Palantir Technologies", "AI 소프트웨어 · 국방", "AI Software", ("팔란티어", "AI 소프트웨어", "국방 AI", "빅데이터"), popular_rank=8),
    _u(Exchange.NASDAQ, "NFLX", "넷플릭스", "Netflix", "스트리밍 · 콘텐츠", "Streaming", ("OTT", "콘텐츠")),
    _u(Exchange.NYSE, "ORCL", "오라클", "Oracle", "클라우드 · 데이터베이스 · AI", "Enterprise Cloud", ("클라우드", "데이터센터", "AI 인프라")),
    _u(Exchange.NYSE, "CRM", "세일즈포스", "Salesforce", "클라우드 · SaaS", "Enterprise SaaS", ("SaaS", "AI 에이전트")),
    _u(Exchange.NASDAQ, "ADBE", "어도비", "Adobe", "소프트웨어 · 크리에이티브", "Software", ("포토샵", "SaaS")),
    _u(Exchange.NASDAQ, "CRWD", "크라우드스트라이크", "CrowdStrike", "사이버보안", "Cybersecurity", ("보안", "클라우드 보안")),
    _u(Exchange.NASDAQ, "PANW", "팔로알토 네트웍스", "Palo Alto Networks", "사이버보안", "Cybersecurity", ("보안", "방화벽")),
    _u(Exchange.NASDAQ, "COIN", "코인베이스", "Coinbase Global", "가상자산 · 거래소", "Crypto Exchange", ("비트코인", "암호화폐", "코인")),
    _u(Exchange.NASDAQ, "MSTR", "스트래티지 (마이크로스트래티지)", "Strategy (MicroStrategy)", "비트코인 · 소프트웨어", "Bitcoin Treasury", ("마이크로스트래티지", "비트코인", "코인")),
    _u(Exchange.NYSE, "IONQ", "아이온큐", "IonQ", "양자컴퓨터", "Quantum Computing", ("양자", "양자컴퓨팅", "퀀텀")),
    _u(Exchange.NASDAQ, "RGTI", "리게티 컴퓨팅", "Rigetti Computing", "양자컴퓨터", "Quantum Computing", ("양자", "양자컴퓨팅")),
    _u(Exchange.NASDAQ, "SMCI", "슈퍼마이크로컴퓨터", "Super Micro Computer", "AI 서버", "AI Servers", ("슈마컴", "AI 서버", "데이터센터")),
    _u(Exchange.NYSE, "BRK.B", "버크셔 해서웨이 B", "Berkshire Hathaway Class B", "지주 · 가치투자", "Conglomerate", ("워렌버핏", "버핏", "가치주")),
    _u(Exchange.NYSE, "JPM", "JP모건 체이스", "JPMorgan Chase", "금융 · 투자은행", "Banking", ("제이피모건", "미국 은행")),
    _u(Exchange.NYSE, "V", "비자", "Visa", "결제 · 금융", "Payments", ("신용카드", "결제")),
    _u(Exchange.NYSE, "MA", "마스터카드", "Mastercard", "결제 · 금융", "Payments", ("신용카드", "결제")),
    _u(Exchange.NYSE, "LLY", "일라이 릴리", "Eli Lilly", "제약 · 비만치료제", "Pharma", ("릴리", "비만치료제", "마운자로", "젭바운드", "헬스케어")),
    _u(Exchange.NYSE, "NVO", "노보 노디스크", "Novo Nordisk", "제약 · 비만치료제", "Pharma", ("위고비", "오젬픽", "비만치료제")),
    _u(Exchange.NYSE, "UNH", "유나이티드헬스그룹", "UnitedHealth Group", "헬스케어 · 보험", "Healthcare", ("헬스케어", "건강보험")),
    _u(Exchange.NYSE, "JNJ", "존슨앤드존슨", "Johnson & Johnson", "헬스케어 · 배당킹", "Healthcare", ("존슨앤존슨", "배당주")),
    _u(Exchange.NASDAQ, "COST", "코스트코", "Costco Wholesale", "유통 · 소비재", "Retail", ("창고형 마트", "소비재")),
    _u(Exchange.NYSE, "WMT", "월마트", "Walmart", "유통 · 필수소비재", "Retail", ("마트", "유통")),
    _u(Exchange.NYSE, "KO", "코카콜라", "Coca-Cola", "음료 · 배당킹", "Beverages", ("콜라", "배당주", "버핏")),
    _u(Exchange.NASDAQ, "PEP", "펩시코", "PepsiCo", "음료 · 배당킹", "Beverages", ("펩시", "배당주")),
    _u(Exchange.NYSE, "MCD", "맥도날드", "McDonald's", "외식 · 배당", "Restaurants", ("햄버거", "프랜차이즈")),
    _u(Exchange.NASDAQ, "SBUX", "스타벅스", "Starbucks", "커피 · 소비재", "Coffee", ("스벅", "커피")),
    _u(Exchange.NYSE, "DIS", "월트 디즈니", "Walt Disney", "엔터테인먼트 · 미디어", "Media", ("디즈니", "콘텐츠")),
    _u(Exchange.NYSE, "LMT", "록히드 마틴", "Lockheed Martin", "미국 방산 · 우주", "Defense", ("방산주", "전투기", "F-35")),
    _u(Exchange.NYSE, "BA", "보잉", "Boeing", "항공 · 우주", "Aerospace", ("비행기", "항공")),
    _u(Exchange.NYSE, "XOM", "엑슨모빌", "Exxon Mobil", "에너지 · 석유 · 배당", "Oil & Gas", ("석유", "에너지", "원유", "배당")),
    _u(Exchange.NYSE, "O", "리얼티 인컴", "Realty Income", "리츠 · 월배당", "Monthly Dividend REIT", ("리얼티인컴", "월배당", "월배당 대장주", "리츠", "배당주")),
    _u(Exchange.NYSE, "CEG", "컨스텔레이션 에너지", "Constellation Energy", "미국 원전 · 전력", "Nuclear Power", ("원자력", "원전", "데이터센터 전력")),
    _u(Exchange.NYSE, "VST", "비스트라 에너지", "Vistra Corp", "미국 전력 · 원전", "Power Generation", ("원전", "전력", "데이터센터")),
    _u(Exchange.NYSE, "RKLB", "로켓 랩", "Rocket Lab", "우주항공 · 발사체", "Space", ("로켓랩", "우주", "위성")),
    # --- US Popular ETFs ---
    _u(Exchange.AMEX, "SPY", "SPDR S&P 500 ETF", "SPDR S&P 500 ETF Trust", "미국 대표지수 ETF", "US S&P 500 ETF", ("스파이", "미국 S&P500", "S&P500", "에스앤피500", "미국지수"), asset_type="etf"),
    _u(Exchange.AMEX, "VOO", "뱅가드 S&P 500 ETF", "Vanguard S&P 500 ETF", "미국 대표지수 ETF", "US S&P 500 ETF", ("부", "뱅가드", "미국 S&P500", "S&P500", "저보수"), asset_type="etf"),
    _u(Exchange.NASDAQ, "QQQ", "인베스코 QQQ (나스닥 100)", "Invesco QQQ Trust", "미국 기술주 ETF", "US Nasdaq 100 ETF", ("큐큐큐", "나스닥100", "나스닥", "기술주 ETF"), asset_type="etf"),
    _u(Exchange.NASDAQ, "QQQM", "인베스코 나스닥 100 미니", "Invesco NASDAQ 100 ETF", "미국 기술주 ETF", "US Nasdaq 100 Mini ETF", ("큐큐큐엠", "나스닥100", "장기투자"), asset_type="etf"),
    _u(Exchange.AMEX, "SCHD", "슈왑 미국 배당주 ETF", "Schwab US Dividend Equity ETF", "미국 배당성장 ETF", "US Dividend Growth ETF", ("슈드", "배당 ETF", "미국 배당주", "배당성장"), asset_type="etf", popular_rank=13),
    _u(Exchange.AMEX, "JEPI", "JP모건 커버드콜 월배당 ETF", "JPMorgan Equity Premium Income ETF", "미국 월배당 ETF", "Monthly Income ETF", ("제피", "월배당", "커버드콜", "고배당 ETF"), asset_type="etf"),
    _u(Exchange.NASDAQ, "JEPQ", "JP모건 나스닥 월배당 ETF", "JPMorgan Nasdaq Equity Premium Income ETF", "미국 월배당 ETF", "Nasdaq Monthly Income ETF", ("제피큐", "월배당", "나스닥 커버드콜", "고배당 ETF"), asset_type="etf"),
    _u(Exchange.NASDAQ, "TQQQ", "나스닥 100 3배 레버리지", "ProShares UltraPro QQQ", "미국 3배 레버리지 ETF", "3x Nasdaq ETF", ("티큐", "티큐큐큐", "나스닥 3배", "레버리지"), asset_type="etf"),
    _u(Exchange.AMEX, "SOXL", "미국 반도체 3배 레버리지", "Direxion Daily Semiconductor Bull 3X", "미국 반도체 3배 ETF", "3x Semiconductor ETF", ("속슬", "반도체 3배", "레버리지", "반도체 ETF"), asset_type="etf"),
    _u(Exchange.NASDAQ, "SOXX", "아이셰어즈 미국 반도체 ETF", "iShares Semiconductor ETF", "미국 반도체 ETF", "Semiconductor ETF", ("반도체 ETF", "미국 반도체"), asset_type="etf"),
    _u(Exchange.NASDAQ, "TLT", "미국 20년 장기국채 ETF", "iShares 20+ Year Treasury Bond ETF", "미국 채권 ETF", "Long Treasury ETF", ("미국 국채", "장기채", "채권", "금리인하", "월배당"), asset_type="etf"),
    _u(Exchange.AMEX, "GLD", "SPDR 골드 트러스트 (금)", "SPDR Gold Shares", "원자재 · 금 ETF", "Gold ETF", ("금", "골드", "안전자산"), asset_type="etf"),
    _u(Exchange.NASDAQ, "IBIT", "블랙록 비트코인 현물 ETF", "iShares Bitcoin Trust", "가상자산 · 비트코인 ETF", "Spot Bitcoin ETF", ("비트코인 ETF", "비트코인", "코인"), asset_type="etf"),
)

_BY_CANONICAL: dict[str, _CatalogEntry] = {
    f"{e.exchange.value}:{e.ticker}": e for e in SYMBOL_CATALOG
}


def extract_chosung(text: str) -> str:
    """Extract Korean initial consonants (초성) from Hangul syllables; keeps ASCII lowercased."""
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if 0xAC00 <= code <= 0xD7A3:
            out.append(_CHOSUNG_LIST[(code - 0xAC00) // 588])
        elif ch in _CHOSUNG_SET:
            out.append(ch)
        elif ch.isalnum():
            out.append(ch.lower())
    return "".join(out)


def is_chosung_query(query: str) -> bool:
    """Return True if query consists exclusively of Korean initial consonants (and spaces)."""
    compact = "".join(query.split())
    return bool(compact) and all(ch in _CHOSUNG_SET for ch in compact)


def lookup_catalog_symbol(exchange: Exchange, ticker: str) -> SymbolSearchItem | None:
    """Look up a curated catalog item by canonical exchange + ticker."""
    entry = _BY_CANONICAL.get(f"{exchange.value}:{ticker.strip().upper()}")
    return entry.to_item() if entry is not None else None


def _score_entry(entry: _CatalogEntry, raw_query: str) -> int:
    q = raw_query.strip().lower()
    if not q:
        return 0
    q_compact = "".join(q.split())

    ticker_l = entry.ticker.lower()
    name_ko_l = entry.name_ko.lower()
    name_ko_compact = "".join(name_ko_l.split())
    name_en_l = entry.name_en.lower()
    sector_l = f"{entry.sector_ko} {entry.sector_en}".lower()
    aliases_l = tuple(a.lower() for a in entry.aliases)

    # 1. Exact matches
    if q_compact == ticker_l or q_compact == f"{entry.exchange.value.lower()}:{ticker_l}":
        return 120
    if q_compact == name_ko_compact or q == name_en_l or any(q == a or q_compact == "".join(a.split()) for a in aliases_l):
        return 110

    # 2. Pure Korean chosung query (e.g. "ㅅㅅㅈㅈ", "ㅎㅇㄴㅅ", "ㅇㅂㄷㅇ")
    if is_chosung_query(q):
        name_cho = extract_chosung(entry.name_ko)
        if q_compact == name_cho:
            return 105
        if name_cho.startswith(q_compact):
            return 92
        if q_compact in name_cho:
            return 80
        for alias in entry.aliases:
            alias_cho = extract_chosung(alias)
            if alias_cho and (alias_cho.startswith(q_compact) or q_compact in alias_cho):
                return 76
        return 0

    # 3. Direct substring / prefix matches
    score = 0
    if ticker_l.startswith(q_compact):
        score = max(score, 96)
    elif q_compact in ticker_l:
        score = max(score, 78)

    if name_ko_compact.startswith(q_compact) or name_en_l.startswith(q):
        score = max(score, 94)
    elif q_compact in name_ko_compact or q in name_en_l:
        score = max(score, 84)

    for alias in aliases_l:
        alias_compact = "".join(alias.split())
        if alias_compact.startswith(q_compact):
            score = max(score, 90)
        elif q_compact in alias_compact or q in alias:
            score = max(score, 80)

    if q in sector_l:
        score = max(score, 72)

    # 4. Multi-token natural-language matching (e.g. "미국 AI 반도체", "한국 방산 대장주")
    tokens = [tok for tok in re.split(r"[\s,/·]+", q) if tok]
    if len(tokens) >= 2:
        haystack = " ".join((ticker_l, name_ko_l, name_en_l, sector_l, " ".join(aliases_l)))
        is_kr = entry.exchange == Exchange.KRX
        is_us = entry.exchange in (Exchange.NASDAQ, Exchange.NYSE, Exchange.AMEX)
        matched_tokens = 0
        market_mismatch = False
        for tok in tokens:
            if tok in _KR_HINTS:
                if is_kr:
                    matched_tokens += 1
                else:
                    market_mismatch = True
                continue
            if tok in _US_HINTS:
                if is_us:
                    matched_tokens += 1
                else:
                    market_mismatch = True
                continue
            if tok in _ETF_HINTS:
                if entry.asset_type == "etf":
                    matched_tokens += 1
                continue
            if tok in haystack or (
                is_chosung_query(tok) and tok in extract_chosung(entry.name_ko)
            ):
                matched_tokens += 1

        if not market_mismatch and matched_tokens >= len(tokens):
            score = max(score, 88 + min(matched_tokens * 2, 10))
        elif not market_mismatch and matched_tokens >= 2 and matched_tokens >= len(tokens) - 1:
            score = max(score, 66 + matched_tokens * 3)

    return score


def matches_symbol_filters(
    *,
    exchange: Exchange,
    asset_type: Literal["stock", "etf"],
    market_filter: Literal["all", "kr", "us"] = "all",
    asset_filter: Literal["all", "stock", "etf"] = "all",
) -> bool:
    """Return True if an item satisfies the requested market (KR/US) and asset type filters."""
    if market_filter == "kr" and exchange not in (Exchange.KRX, Exchange.NXT):
        return False
    if market_filter == "us" and exchange not in (Exchange.NASDAQ, Exchange.NYSE, Exchange.AMEX):
        return False
    return not (asset_filter != "all" and asset_type != asset_filter)


def search_symbol_catalog_page(
    query: str,
    *,
    limit: int = 20,
    offset: int = 0,
    market: Literal["all", "kr", "us"] = "all",
    asset_type: Literal["all", "stock", "etf"] = "all",
) -> tuple[list[SymbolSearchItem], int, bool]:
    """Deterministically search and paginate curated KR/US symbols with market/asset filters."""
    bounded_limit = max(1, min(limit, 50))
    bounded_offset = max(0, offset)
    cleaned = query.strip()

    filtered = [
        entry
        for entry in SYMBOL_CATALOG
        if matches_symbol_filters(
            exchange=entry.exchange,
            asset_type=entry.asset_type,
            market_filter=market,
            asset_filter=asset_type,
        )
    ]

    if not cleaned:
        ordered = sorted(
            filtered,
            key=lambda item: (item.popular_rank, 0 if item.exchange == Exchange.KRX else 1, item.ticker),
        )
        total = len(ordered)
        page = [e.to_item() for e in ordered[bounded_offset : bounded_offset + bounded_limit]]
        return (page, total, bounded_offset + len(page) < total)

    scored: list[tuple[int, int, _CatalogEntry]] = []
    for entry in filtered:
        s = _score_entry(entry, cleaned)
        if s > 0:
            scored.append((s, -entry.popular_rank, entry))

    scored.sort(key=lambda row: (row[0], row[1], row[2].ticker), reverse=True)
    total = len(scored)
    page = [
        entry.to_item()
        for _, _, entry in scored[bounded_offset : bounded_offset + bounded_limit]
    ]
    return (page, total, bounded_offset + len(page) < total)


def search_symbol_catalog(query: str, *, limit: int = 10) -> list[SymbolSearchItem]:
    """Deterministically search curated KR/US symbols by name, ticker, chosung, or theme."""
    items, _, _ = search_symbol_catalog_page(query, limit=limit, offset=0)
    return items


def parse_ai_symbol_candidates(raw_content: str, *, limit: int = 5) -> list[SymbolSearchItem]:
    """Strictly parse and validate AI-suggested symbol JSON; invalid tickers are dropped."""
    text = raw_content.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    try:
        payload: Any = json.loads(text)
    except ValueError:
        return []

    if not isinstance(payload, dict):
        return []
    raw_items = payload.get("items")
    if not isinstance(raw_items, list):
        return []

    results: list[SymbolSearchItem] = []
    seen: set[str] = set()
    for entry in raw_items:
        if len(results) >= limit:
            break
        if not isinstance(entry, dict):
            continue
        raw_ex = str(entry.get("exchange", "")).strip().upper()
        raw_ticker = str(entry.get("ticker", "")).strip().upper()
        try:
            exchange = Exchange(raw_ex)
        except ValueError:
            continue
        if exchange == Exchange.KRX and not _KRX_TICKER_RE.fullmatch(raw_ticker):
            continue
        if exchange in (Exchange.NASDAQ, Exchange.NYSE, Exchange.AMEX) and not _US_TICKER_RE.fullmatch(raw_ticker):
            continue
        try:
            symbol = Symbol(exchange=exchange, ticker=raw_ticker)
        except ValidationError:
            continue

        if symbol.canonical in seen:
            continue
        seen.add(symbol.canonical)

        reason = str(entry.get("reason", "")).strip()[:120]
        known = _BY_CANONICAL.get(symbol.canonical)
        if known is not None:
            results.append(
                SymbolSearchItem(
                    symbol=symbol,
                    name_ko=known.name_ko,
                    name_en=known.name_en,
                    sector_ko=known.sector_ko,
                    sector_en=known.sector_en,
                    asset_type=known.asset_type,
                    source="ai",
                    reason=reason,
                )
            )
            continue

        name_ko = str(entry.get("name_ko", "")).strip()[:80] or raw_ticker
        name_en = str(entry.get("name_en", "")).strip()[:80] or name_ko
        sector_ko = str(entry.get("sector_ko", "")).strip()[:60]
        sector_en = str(entry.get("sector_en", "")).strip()[:60]
        raw_asset = str(entry.get("asset_type", "stock")).strip().lower()
        asset_type: Literal["stock", "etf"] = "etf" if raw_asset == "etf" else "stock"
        results.append(
            SymbolSearchItem(
                symbol=symbol,
                name_ko=name_ko,
                name_en=name_en,
                sector_ko=sector_ko,
                sector_en=sector_en,
                asset_type=asset_type,
                source="ai",
                reason=reason,
            )
        )
    return results


# ---------------------------------------------------------------------------
# Cross-Border Risk & Theme Metadata (Shared by Risk X-Ray & Market Radar)
# ---------------------------------------------------------------------------

ThemeId = Literal[
    "semiconductors_ai",
    "big_tech_cloud",
    "ev_battery_auto",
    "bio_healthcare",
    "finance_dividend",
    "defense_shipbuilding",
    "power_nuclear",
    "crypto_high_beta",
    "broad_index_us",
    "broad_index_kr",
    "safe_haven_gold_bond",
    "consumer_media",
    "unclassified",
]


@dataclass(frozen=True)
class CatalogRiskMeta:
    """Deterministic cross-border risk classification for a stock or ETF."""

    theme_id: ThemeId
    leverage_factor: Decimal
    underlying_currency: Currency | None
    name_ko: str
    name_en: str


_LEVERAGE_OVERRIDES: dict[str, Decimal] = {
    "NASDAQ:TQQQ": Decimal("3"),
    "AMEX:SOXL": Decimal("3"),
    "AMEX:UPRO": Decimal("3"),
    "NASDAQ:SQQQ": Decimal("-3"),
    "AMEX:SOXS": Decimal("-3"),
    "KRX:122630": Decimal("2"),
    "KRX:233740": Decimal("2"),
    "KRX:252670": Decimal("-2"),
    "KRX:114800": Decimal("-1"),
}

_KR_UNHEDGED_US_TICKERS: frozenset[str] = frozenset(
    {
        "360750",  # TIGER 미국S&P500
        "379800",  # KODEX 미국S&P500TR
        "133690",  # TIGER 미국나스닥100
        "379810",  # KODEX 미국나스닥100TR
        "381180",  # TIGER 미국필라델피아반도체나스닥
        "458730",  # TIGER 미국배당다우존스
        "390390",  # KODEX 미국반도체MV
        "465580",  # ACE 미국빅테크TOP7 Plus
    }
)


def _classify_theme(entry: _CatalogEntry) -> ThemeId:
    text = f"{entry.name_ko} {entry.name_en} {entry.sector_ko} {entry.sector_en}".lower()
    if any(k in text for k in ("반도체", "semiconductor", "hbm", "필라델피아", "soxx", "soxl", "nvda", "tsm", "amd", "asml")):
        return "semiconductors_ai"
    if any(k in text for k in ("방산", "조선", "우주", "defense", "aerospace", "shipbuilding")):
        return "defense_shipbuilding"
    if any(k in text for k in ("전력", "원전", "에너지", "utility", "nuclear", "power", "oil")):
        return "power_nuclear"
    if any(k in text for k in ("배터리", "2차전지", "전기차", "자동차", "모빌리티", "ev", "battery", "auto")):
        return "ev_battery_auto"
    if any(k in text for k in ("바이오", "제약", "헬스케어", "의료", "bio", "pharma", "health")):
        return "bio_healthcare"
    if any(k in text for k in ("암호화폐", "비트코인", "코인", "crypto", "bitcoin", "coinbase")):
        return "crypto_high_beta"
    if any(k in text for k in ("금", "채권", "국채", "gold", "bond", "treasury", "safe haven")):
        return "safe_haven_gold_bond"
    if any(k in text for k in ("금융", "은행", "보험", "배당", "증권", "finance", "bank", "dividend", "reit")):
        return "finance_dividend"
    if entry.asset_type == "etf" and any(k in text for k in ("s&p", "나스닥", "nasdaq", "미국", "us market", "dow", "russell")):
        return "broad_index_us"
    if entry.asset_type == "etf" and any(k in text for k in ("코스피", "코스닥", "kospi", "kosdaq", "200", "인버스", "레버리지")):
        return "broad_index_kr"
    if any(k in text for k in ("ai", "빅테크", "클라우드", "소프트웨어", "인터넷", "플랫폼", "tech", "cloud", "software")):
        return "big_tech_cloud"
    if any(k in text for k in ("엔터", "게임", "소비", "식품", "화장품", "유통", "미디어", "consumer", "retail", "media")):
        return "consumer_media"
    return "unclassified"


def catalog_names(symbol: Symbol) -> tuple[str, ...]:
    """Return every catalog name and alias a user may write for `symbol`, ticker included."""
    entry = _BY_CANONICAL.get(symbol.canonical)
    if entry is None:
        return (symbol.ticker,)
    return (symbol.ticker, entry.name_ko, entry.name_en, *entry.aliases)


def lookup_catalog_meta(symbol: Symbol) -> CatalogRiskMeta:
    """Resolve deterministic cross-border theme, leverage, and FX exposure for a Symbol."""
    entry = _BY_CANONICAL.get(symbol.canonical)
    leverage = _LEVERAGE_OVERRIDES.get(symbol.canonical, Decimal("1"))
    if entry is None:
        return CatalogRiskMeta(
            theme_id="unclassified",
            leverage_factor=leverage,
            underlying_currency=symbol.exchange.currency,
            name_ko=symbol.ticker,
            name_en=symbol.ticker,
        )
    underlying_ccy: Currency | None = (
        Currency.USD
        if (entry.exchange == Exchange.KRX and entry.ticker in _KR_UNHEDGED_US_TICKERS)
        else entry.exchange.currency
    )
    return CatalogRiskMeta(
        theme_id=_classify_theme(entry),
        leverage_factor=leverage,
        underlying_currency=underlying_ccy,
        name_ko=entry.name_ko,
        name_en=entry.name_en,
    )
