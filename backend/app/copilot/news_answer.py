"""What the agent may say when a chat asked for news and no search returned any.

A model without results writes market commentary from memory and dates it to this year. A prompt
does not stop that reliably, so the reply is then built here from the values the tools returned.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from app.copilot.turn import TurnState

_NEWS = re.compile(r"뉴스|기사|속보|헤드라인|\bnews\b|\bheadlines?\b", re.IGNORECASE)
# Questions about the search setting or an alert, not about news.
_NOT_NEWS = re.compile(r"(?:뉴스|웹)\s*검색\s*(?:은|을|를|이)?\s*(?:어떻게|방법|기능|설정|연결|켜|끄|꺼)|알림|감시")
_CURRENT_EVENTS = re.compile(
    r"업황|시황|동향|이슈|소식|전망|요즘|최근|상황|분위기|왜|\b(?:outlook|trends?|why|latest|recent|happening)\b",
    re.IGNORECASE,
)
SEARCH_FIRST = "The user asked for news. Call web_search before you answer."
NOT_CONNECTED = "웹 검색이 꺼져 있어요. 설정 > AI 연결 > 웹 검색에서 켤 수 있어요."
_TITLES = {
    "get_live_quote": "현재가",
    "get_technical_analysis": "일봉 지표",
    "get_portfolio_summary": "내 계좌",
    "get_risk_limits": "리스크 한도",
}


def asks_for_news(message: str) -> bool:
    return bool(_NEWS.search(message)) and not _NOT_NEWS.search(message)


_RULE_WORDS = re.compile(r"조건|규칙|전략|매수|매도|손절|익절|비중|사(?:는|게|고|줘|자)|파는|팔|바꿔|추가|\b(?:buy|sell|rule|strategy)\b", re.IGNORECASE)


def asks_only_for_news(message: str) -> bool:
    return asks_for_news(message) and _RULE_WORDS.search(message) is None


def fact_tables(facts: Mapping[str, Any]) -> Iterable[str]:
    flat = {name: value for name, value in facts.items() if isinstance(value, str)}
    if flat:
        rows = "\n".join(f"| {name} | {value} |" for name, value in flat.items())
        yield f"| 항목 | 값 |\n|---|---|\n{rows}"
    for name, group in facts.items():
        if isinstance(group, Mapping):
            yield f"**{name}**"
            yield from fact_tables(group)


def _known_values(observations: Iterable[Mapping[str, Any]]) -> Iterable[str]:
    for seen in observations:
        result = seen["result"]
        if not isinstance(result, Mapping) or not isinstance(facts := result.get("facts_ko"), Mapping):
            continue
        yield " · ".join(filter(None, ("#### " + _TITLES[seen["tool"]], result.get("symbol"))))
        yield from fact_tables(facts)


def checked_answer(
    markdown: str,
    *,
    message: str,
    turn: TurnState,
    search_connected: bool,
    observations: Iterable[Mapping[str, Any]],
    ko: bool,
) -> str:
    """The model's answer, or one without its commentary when the news it needs was not found."""
    if turn.sources:
        return markdown
    wanted = asks_for_news(message)
    if not turn.search_failures and (not wanted or turn.earlier_urls):
        return markdown

    if ko:
        if turn.search_failures:
            reason = turn.search_failures[-1]
        else:
            reason = "검색을 하지 못했어요." if search_connected else NOT_CONNECTED
        notice = f"**뉴스를 찾지 못했어요.** {reason}"
    else:
        notice = (
            "**No news was found.** "
            + ("The web search returned nothing usable." if search_connected
               else "Web search is off. Turn it on under Settings > AI > Web search.")
        )  # fmt: skip
    if not wanted and not _CURRENT_EVENTS.search(message):
        return f"{notice}\n\n{markdown}"
    values = list(_known_values(observations)) if ko else []
    if ko:
        notice += "\n\n확인하지 못한 시황을 기억으로 쓰지 않으려고 뉴스 내용은 비워 두었어요."
    else:
        notice += "\n\nNothing about current events is written here, because it could not be checked."
    if values:
        notice += "\n\n### 조회한 값"
    return "\n\n".join([notice, *values])
