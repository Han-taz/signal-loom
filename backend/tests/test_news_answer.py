"""A chat that found no news says so and shows no commentary from memory."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from app.copilot.news_answer import asks_for_news
from app.search.models import SearchError
from tests.test_agent_turns import Model, call, chat, final

MEMORY = "### 2026년 반도체 업황 핵심 포인트\n- HBM 수요가 늘고 있습니다."
SEARCH = call(("web_search", {"query": "반도체 업황"}))


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("요즘 반도체 업황 어때? 뉴스 찾아봐", True),
        ("Samsung headlines please", True),
        ("뉴스 검색은 어떻게 켜?", False),
        ("웹 검색 설정 방법 알려줘", False),
        ("삼성전자 지금 과매수야?", False),
    ],
)
def test_which_messages_ask_for_news(message: str, expected: bool) -> None:
    assert asks_for_news(message) is expected


async def test_a_failed_search_leaves_no_commentary(tmp_path: Path) -> None:
    async with chat(tmp_path, Model(SEARCH, final(MEMORY, "더 보기"))) as session:
        body = await session.say("요즘 반도체 업황 어때? 뉴스 찾아봐")
    assert "뉴스를 찾지 못했어요" in body["reply_text"]
    assert "GDELT: 영어 검색어만" in body["reply_text"]
    assert "HBM" not in body["reply_text"] and "2026년" not in body["reply_text"]
    assert "더 보기" not in body["suggestions"]


async def test_a_search_without_results_is_not_filled_in(tmp_path: Path) -> None:
    async with chat(tmp_path, Model(SEARCH, final(MEMORY))) as session:
        async def nothing(_query: str, *, days: int = 7) -> list[object]:
            return []

        session.app.state.web_search.search = nothing
        body = await session.say("반도체 업황 어때?")
    assert "최근 7일 안의 뉴스가 검색되지 않았어요" in body["reply_text"]
    assert "HBM" not in body["reply_text"]


async def test_a_model_that_skips_the_search_is_sent_back_once(tmp_path: Path) -> None:
    model = Model(final(MEMORY), final(MEMORY))
    async with chat(tmp_path, model) as session:
        body = await session.say("반도체 뉴스 정리해줘")
    assert "Call web_search" in str(model.prompts[1]["tool_observations"])
    assert date.fromisoformat(model.prompts[0]["today_in_seoul"]) >= date(2026, 12, 25)
    assert "HBM" not in body["reply_text"] and "뉴스를 찾지 못했어요" in body["reply_text"]


async def test_without_a_connection_the_reply_says_how_to_connect(tmp_path: Path) -> None:
    async with chat(tmp_path, Model(final(MEMORY)), search=False) as session:
        body = await session.say("반도체 뉴스 정리해줘")
    assert "설정 > AI 연결 > 웹 검색" in body["reply_text"] and "HBM" not in body["reply_text"]


async def test_values_from_other_tools_stay(tmp_path: Path) -> None:
    quote = ("get_live_quote", {"exchange": "NASDAQ", "ticker": "AAPL"})
    calls = call(quote, ("web_search", {"query": "애플 뉴스"}))
    async with chat(tmp_path, Model(calls, final(MEMORY))) as session:
        async def refuse(_query: str, *, days: int = 7) -> list[object]:
            raise SearchError("down", "검색 서비스가 답하지 않았어요.")

        session.app.state.web_search.search = refuse
        body = await session.say("애플 뉴스 찾아줘")
    text = body["reply_text"]
    assert "애플(AAPL)" in text and "NASDAQ:" not in text and "| 가격 | $" in text and "HBM" not in text


async def test_found_news_and_other_questions_keep_the_answer(tmp_path: Path) -> None:
    found = call(("web_search", {"query": "Apple news"}))
    async with chat(tmp_path, Model(found, final("애플이 올랐어요."), final("RSI는 지표예요."))) as session:
        assert "애플이 올랐어요." in (await session.say("애플 뉴스 찾아줘"))["reply_text"]
        assert "RSI는 지표예요." in (await session.say("RSI가 뭐야?"))["reply_text"]


async def test_a_reply_that_was_cut_off_is_never_shown_as_json(tmp_path: Path) -> None:
    found = call(("web_search", {"query": "Apple news"}))
    cut = '```json\n{"type": "final", "markdown": "### 애플\\n- 신제품을 발표'
    async with chat(tmp_path, Model(found, cut)) as session:
        body = await session.say("애플 뉴스 찾아줘")
    assert "markdown" not in body["reply_text"] and "```" not in body["reply_text"]
