"""Modular Skill Registry for SignalLoom's tool-calling Copilot Agent.

Each Skill bundles domain instructions, trigger heuristics, and a scoped set of
read-only tools so the model behaves like a real quantitative trading agent
rather than a stateless chatbot.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class CopilotSkillSpec(BaseModel):
    """Inspectable skill definition exposed to both the agent loop and UI."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name_ko: str
    name_en: str
    description_ko: str
    description_en: str
    tools: tuple[str, ...]
    triggers: tuple[str, ...]
    instructions: str


SKILL_CATALOG: tuple[CopilotSkillSpec, ...] = (
    CopilotSkillSpec(
        id="stock_analysis",
        name_ko="종목 실시간 분석",
        name_en="Live Stock Analysis",
        description_ko="종목 검색·실시간 KIS 현재가·OHLCV 기술적 지표(RSI/이동평균/수익률/거래량)를 직접 조회해 분석합니다.",
        description_en="Resolves any KRX/US ticker and inspects live quotes plus exact Decimal technical indicators.",
        tools=(
            "search_symbol",
            "get_live_quote",
            "get_technical_analysis",
            "get_portfolio_summary",
        ),
        triggers=(
            "봐줘",
            "분석",
            "어때",
            "전망",
            "주가",
            "차트",
            "rsi",
            "이평",
            "추천",
            "종목",
            "살만",
            "팔까",
            "현재가",
            "시세",
            "analyze",
            "price",
            "quote",
            "technical",
            "stock",
        ),
        instructions=(
            "Skill [stock_analysis]:\n"
            "1. When the user mentions a stock/ETF by name or ticker, FIRST call `search_symbol` if you are not 100% sure of the exact `<EXCHANGE>` (`KRX`/`NASDAQ`/`NYSE`/`AMEX`) and `<TICKER>` (e.g. KRX 6-digit code like `010130`).\n"
            "2. Once you have the exact exchange & ticker, call `get_live_quote` AND `get_technical_analysis` (in parallel!) to fetch the real live price, volume, RSI(14), SMA(5/20/60), 1d/5d/20d/60d returns, and 60d high/low position.\n"
            "3. Optionally call `get_portfolio_summary` if checking whether the user already holds the stock.\n"
            "4. Present a crisp Markdown report with a real-data summary table (현재가, RSI, 이평선 배열, 최근 수익률, 60일 고점 대비), key support/resistance levels, and clear actionable next steps.\n"
            "5. NEVER claim you cannot fetch live prices if tools returned real numbers. If a specific broker lookup fails, state the exact tool error transparently."
        ),
    ),
    CopilotSkillSpec(
        id="portfolio_audit",
        name_ko="계좌·리스크 점검",
        name_en="Portfolio & Risk Audit",
        description_ko="실제 계좌 잔고·보유 종목 비중·평가손익·리스크 한도·최근 주문 거절 영수증을 점검합니다.",
        description_en="Inspects live balances, holdings, weights, active risk limits, and recent decision receipts.",
        tools=(
            "get_portfolio_summary",
            "get_risk_limits",
            "get_recent_receipts",
            "list_workflows_and_schedules",
        ),
        triggers=(
            "계좌",
            "잔고",
            "보유",
            "포트폴리오",
            "수익률",
            "손익",
            "비중",
            "예수금",
            "현금",
            "한도",
            "리스크",
            "영수증",
            "거절",
            "portfolio",
            "balance",
            "position",
            "holding",
            "risk",
            "cash",
        ),
        instructions=(
            "Skill [portfolio_audit]:\n"
            "1. Call `get_portfolio_summary` and `get_risk_limits` (and `get_recent_receipts` if failures/rejections are asked about).\n"
            "2. Summarize total equity, available cash, per-position weight & unrealized PnL in a Markdown table.\n"
            "3. Highlight any concentration risks vs `max_symbol_weight` or `max_order_notional_krw`."
        ),
    ),
    CopilotSkillSpec(
        id="strategy_workbench",
        name_ko="전략·스케줄 워크벤치",
        name_en="Strategy & Schedule Workbench",
        description_ko="저장된 자동매매 전략과 실행 스케줄 상태를 조회하고 지표 기반 전략 파라미터를 제안합니다.",
        description_en="Inspects saved workflows, active schedules, and live indicators to propose strategy parameters.",
        tools=(
            "list_workflows_and_schedules",
            "search_symbol",
            "get_live_quote",
            "get_technical_analysis",
            "get_risk_limits",
            "get_workflow",
            "list_node_types",
            "edit_workflow",
            "create_workflow",
            "propose_delete_workflow",
        ),
        triggers=(
            "전략",
            "워크플로우",
            "스케줄",
            "자동매매",
            "백테스트",
            "노드",
            "손절",
            "익절",
            "workflow",
            "strategy",
            "schedule",
            "backtest",
        ),
        instructions=(
            "Skill [strategy_workbench]:\n"
            "1. Call `list_workflows_and_schedules` when the user asks about their saved strategies or running schedules.\n"
            "2. Combine live technical indicators (`get_technical_analysis`) with `get_risk_limits` when suggesting entry/stop-loss parameters.\n"
            "3. Remind the user that SignalLoom previews every workflow edit via an interactive card and never submits orders autonomously."
        ),
    ),
    CopilotSkillSpec(
        id="market_radar_and_gurus",
        name_ko="시황 레이더 · 유명인 13F",
        name_en="Market Radar & Guru 13F",
        description_ko="최신 시장 레이더 브리핑과 유명 투자자(버핏·드러켄밀러 등) SEC 13F 포트폴리오를 조회합니다.",
        description_en="Fetches the latest Market Radar briefing and curated SEC 13F guru holdings.",
        tools=(
            "get_market_radar",
            "get_guru_holdings",
            "get_live_quote",
        ),
        triggers=(
            "유명인",
            "구루",
            "버핏",
            "버크셔",
            "드러켄밀러",
            "캐시우드",
            "아크",
            "13f",
            "레이더",
            "시황",
            "브리핑",
            "시장",
            "추종",
            "guru",
            "buffett",
            "radar",
            "briefing",
            "market",
        ),
        instructions=(
            "Skill [market_radar_and_gurus]:\n"
            "1. Call `get_market_radar` for overall market regime/signals, and `get_guru_holdings` (with empty `guru_id` to list gurus, or specific `guru_id` like `buffett` / `druckenmiller` / `cathie-wood`) for 13F portfolios.\n"
            "2. Present top holdings and weights cleanly in a Markdown table."
        ),
    ),
    CopilotSkillSpec(
        id="news_and_watches",
        name_ko="뉴스 검색 · 감시 알림",
        name_en="Web News & Watches",
        description_ko="웹에서 시장 뉴스를 찾아 출처·날짜와 함께 정리하고, 가격이나 시각에 맞춰 알려 주는 감시를 만듭니다.",
        description_en="Finds market news with sources and dates, and sets price or time alerts.",
        tools=("web_search", "search_symbol", "list_watches", "create_watch", "delete_watch"),
        triggers=(
            "뉴스",
            "기사",
            "소식",
            "검색",
            "이슈",
            "알려줘",
            "알림",
            "감시",
            "news",
            "headline",
            "search",
            "alert",
            "notify",
            "watch",
            "remind",
        ),
        instructions=(
            "Skill [news_and_watches]:\n"
            "1. For news, call `web_search` with a short query about the topic or the stock the user named. Put nothing about the user in it.\n"
            "2. Answer with one line per article: what it says, source, date, and link. `date_kind: seen` means the date the provider found it, `updated` the day the page last changed.\n"
            "3. For an alert, call `search_symbol` if the exchange is not certain, then `create_watch`. Ask when the level or the time is missing.\n"
            "4. A watch only notifies. It never orders."
        ),
    ),
)

SKILLS_BY_ID: dict[str, CopilotSkillSpec] = {s.id: s for s in SKILL_CATALOG}


def select_skills_for_turn(
    *,
    message: str,
    page: str,
    has_active_workflow: bool,
) -> list[CopilotSkillSpec]:
    """Select the 1-3 most relevant skills for this user turn."""
    lower = message.lower()
    matched: list[CopilotSkillSpec] = []
    for skill in SKILL_CATALOG:
        if any(trigger in lower for trigger in skill.triggers):
            matched.append(skill)

    if not matched:
        if page in {"/gurus", "/discover"}:
            matched.append(SKILLS_BY_ID["market_radar_and_gurus"])
        elif page in {"/studio", "/strategies"} or has_active_workflow:
            matched.append(SKILLS_BY_ID["strategy_workbench"])
        # Default to stock_analysis + portfolio_audit so any stock/account question has tools ready
        if SKILLS_BY_ID["stock_analysis"] not in matched:
            matched.append(SKILLS_BY_ID["stock_analysis"])
        if SKILLS_BY_ID["portfolio_audit"] not in matched:
            matched.append(SKILLS_BY_ID["portfolio_audit"])
    return matched[:3]
