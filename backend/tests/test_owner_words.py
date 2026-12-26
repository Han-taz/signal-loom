"""One stored alert for each event, Korean everywhere, and AI answers about shares from the records."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import aiosqlite
import pytest

from app.copilot.share_answers import (
    ShareReport,
    StockShares,
    StrategyShares,
    asks_about_shares,
    guarded_answer,
    names_a_missing_button,
    protect_answer,
    why_not_sold,
)
from app.db.store import StateStore
from app.domain.models import OrderSide, Symbol, TradingMode
from app.notifications.base import AlertEvent, AlertSeverity, CompositeNotifier
from app.notifications.outbox import DurableOutboxNotifier
from app.notifications.wording import broker_words, more_than_held_words
from app.scheduler.models import ScheduleRunStatus, StrategyRunSummary
from app.scheduler.service import notices_after
from app.workflow.models import ExecutionPolicy
from tests.conftest import unreadable
from tests.shared_account import KR, US, Desk
from tests.test_ownership import Client, client, schedule
from tests.test_shared_account import bought, desk, open_sale, wants_out

__all__ = ["client", "desk"]  # the fixtures

NOW = datetime(2026, 12, 4, 6, tzinfo=UTC)
D = Decimal


# --- What stays known after a run ---------------------------------------------


def _ran(status: ScheduleRunStatus, *notices: str) -> StrategyRunSummary:
    return StrategyRunSummary(
        run_id="r", workflow_id="wf", schedule_id="s", mode=TradingMode.PAPER, execution_policy=ExecutionPolicy.AUTO,
        as_of_utc=NOW, status=status, intents_emitted=0, orders_submitted=0, orders_rejected=0, notices=notices,
    )  # fmt: skip


BEFORE = ("shares_disputed:KRX:005930", "sale_waits:KRX:000660")


@pytest.mark.parametrize(
    ("summary", "finishing", "after"),
    [
        # After the close and during the full stop nothing new is known, and the owner looks then.
        (_ran("skipped_market_closed"), None, BEFORE),
        (_ran("blocked_kill_switch"), "KRX:000660", BEFORE),
        (_ran("completed"), None, ()),
        (_ran("completed", "sale_waits:KRX:005930"), None, ("sale_waits:KRX:005930",)),
        # It settled one stock and says nothing about the other.
        (_ran("completed"), "KRX:000660", BEFORE[:1]),
        # A run that broke off still reports its waiting sale, or nobody would try it again.
        (_ran("halted_node_error", "sale_waits:KRX:005930"), None, ("sale_waits:KRX:005930", BEFORE[0])),
    ],
)
def test_a_run_replaces_only_the_notices_it_can_judge(
    summary: StrategyRunSummary, finishing: str | None, after: tuple[str, ...]
) -> None:
    assert notices_after(BEFORE, summary, Symbol.parse(finishing) if finishing else None) == after


async def test_a_waiting_sale_is_still_named_after_the_close(desk: Desk) -> None:
    await bought(desk)
    await wants_out(desk)
    desk.world.faults = {"list"}
    desk.world.outside_order(OrderSide.BUY, 5)
    await desk.loop(300)
    waits = f"sale_waits:{US.canonical}"
    assert waits in (await desk.store.get_schedule("wf") or {})["notices"]
    desk.world.now += timedelta(hours=9)
    assert (await desk.run("wf")).status == "skipped_market_closed"
    assert waits in (await desk.store.get_schedule("wf") or {})["notices"]


# --- One stored alert ----------------------------------------------------------


class _Channel:
    name = "telegram"
    broken = True

    async def send(self, event: AlertEvent) -> None:
        if self.broken:
            raise RuntimeError("no network")

    async def close(self) -> None:
        return None


def _alert(kind: str) -> AlertEvent:
    return AlertEvent(kind=kind, severity=AlertSeverity.WARNING, title="알림", message="내용", occurred_at_utc=NOW)


async def test_only_an_unseen_alert_that_a_channel_refused_counts_as_undelivered() -> None:
    store = StateStore(Path(":memory:"))
    await store.open()
    try:
        await DurableOutboxNotifier(CompositeNotifier(), store).send(_alert("without_a_channel"))
        assert await store.count_undelivered_alerts() == (0, None), "nothing failed, there is no channel"
        channel = _Channel()
        outbox = DurableOutboxNotifier(CompositeNotifier([channel]), store)
        await outbox.send(_alert("refused"))
        assert await store.count_undelivered_alerts() == (1, NOW)
        channel.broken = False
        await outbox.send(_alert("arrived"))
        rows = {str(row["kind"]): row for row in await store.list_alerts()}
        assert {kind: row["status"] for kind, row in rows.items()} == {
            "without_a_channel": "no_channel", "refused": "pending", "arrived": "delivered",
        }  # fmt: skip
        await store.mark_alerts_seen([int(str(rows["refused"]["id"]))])
        assert await store.count_undelivered_alerts() == (0, None), "the owner read it in the app"
    finally:
        await store.close()


async def test_alerts_of_an_older_version_are_not_asked_about(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    store = StateStore(path)
    await store.open()
    await store.enqueue_alert_outbox(_alert("old"), max_attempts=5, next_retry_at_utc=NOW, last_error="", status="delivered")
    await store.close()
    async with aiosqlite.connect(path) as conn:
        await conn.execute("ALTER TABLE alert_outbox DROP COLUMN seen_at_utc")
        await conn.commit()
    store = StateStore(path)
    await store.open()
    try:
        assert [row["seen_at_utc"] is not None for row in await store.list_alerts()] == [True]
    finally:
        await store.close()


# --- Korean ----------------------------------------------------------------------


def test_the_check_of_every_alert_finds_english_and_codes() -> None:
    """`tests/conftest.py` runs it on each alert that the app builds in any test."""
    assert unreadable("A stop does not protect every share")
    assert unreadable("매도를 기다림: sale_waits")
    assert unreadable("손절이 지키지 못함: KRX:005930")
    assert unreadable("손절이 지키지 못함: 005930") is None


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        ("KIS rejected /uapi/order (APBK0919): 장운영일자가 주문일과 상이합니다", "증권사 답: 장운영일자가 주문일과 상이합니다"),
        ("KIS server error HTTP 500 on /uapi", "증권사가 이유를 알리지 않았습니다."),
        (None, "증권사가 이유를 알리지 않았습니다."),
    ],
)
def test_the_brokers_own_words_come_without_its_codes(answer: str | None, said: str) -> None:
    assert broker_words(answer) == said


def test_the_refusal_of_a_share_count_says_how_many_are_possible() -> None:
    assert more_than_held_words(D(40), D(12)).endswith("28주까지 적을 수 있습니다.")


# --- What the AI pane says ---------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "question"),
    [
        ("왜 안 팔았어?", "not_sold"),
        ("내 삼성전자 5주를 지켜 줘", "protect"),
        ("내 주식 좀 보호해줘", "protect"),
        ("삼성전자 왜 아직도 안 팔린 거야?", "not_sold"),
        ("손절이 왜 안 됐어?", "not_sold"),
        ("Why was it not sold?", "not_sold"),
        ("내 주식 몇 주를 지켜 줘?", "guarded"),
        ("이 전략이 어떤 주식을 지켜?", "guarded"),
        ("지금 지키는 게 몇 주야?", "guarded"),
        ("How many shares are guarded?", "guarded"),
        ("손절 7% 추가해줘", None),
        ("내 주식 다 지켜줘", "protect"),
        ("내 전략 왜 자꾸 거절돼?", None),
        ("왜 안 샀어?", None),
        ("삼성전자 10주 팔아줘", None),
    ],
)
def test_questions_about_shares_are_told_from_wishes(message: str, question: str | None) -> None:
    assert asks_about_shares(message) == question


def _strategy(**patch: Any) -> StrategyShares:
    return StrategyShares(**{
        "workflow_id": "wf", "name": "삼성 손절", "enabled": True, "policy": ExecutionPolicy.AUTO, "has_stop": True,
        "stocks": (StockShares(symbol="KRX:005930", bought=D(10), guarded=D(4), reason="outside_sale"),),
        "whole_positions": (), "notices": ("shares_disputed:KRX:005930",), "last_run_at_utc": NOW,
        "last_status": "completed", "refused": False, **patch,
    })  # fmt: skip


def _report(*strategies: StrategyShares, halted: bool = False) -> ShareReport:
    return ShareReport(halted=halted, held={"KRX:005930": D(40), "KRX:000660": D(3)}, strategies=strategies)


def test_the_count_names_what_is_guarded_and_what_nobody_guards() -> None:
    said = guarded_answer(_report(_strategy()))
    assert "계좌에 40주" in said and "산 것 10주" in said and "**4주**" in said
    assert "나머지 6주" in said and "내 주식 수 알려주기" in said
    assert "KRX:005930 36주" in said and "KRX:000660 3주" in said
    assert "보장하지 않" in said


@pytest.mark.parametrize(
    ("patch", "words"),
    [
        ({"enabled": False}, "멈춰 있어 지금은 아무것도 지키지 않아요"),
        ({"policy": ExecutionPolicy.DRY_RUN}, "실제로 팔지 않아요"),
        ({"policy": ExecutionPolicy.APPROVAL_REQUIRED}, "승인해야 팔려요"),
        ({"has_stop": False}, "손절이 없는 규칙"),
    ],
)
def test_no_answer_promises_a_sale_that_the_settings_prevent(patch: dict[str, Any], words: str) -> None:
    report = _report(_strategy(**patch))
    assert words in guarded_answer(report) and words in why_not_sold(report)


@pytest.mark.parametrize(
    ("patch", "words"),
    [
        ({}, "알 수 없어 팔지 않아요"),
        ({"notices": ("sale_waits:KRX:005930",)}, "30초마다 다시 시도"),
        ({"notices": ("sale_given_up:KRX:005930",)}, "내일까지 다시 시도하지 않아요"),
        ({"notices": ("sale_withheld:KRX:005930",)}, "직접 취소한 매도"),
        ({"stocks": (), "notices": ("hand_bought_shares_not_guarded:KRX:005930",)}, "산 주식이 아니라서"),
        ({"stocks": (), "notices": (), "last_status": "halted_node_error"}, "끝까지 계산하지 못했어요"),
        ({"stocks": (), "notices": (), "last_status": "skipped_market_closed"}, "장이 닫혀"),
        ({"stocks": (), "notices": (), "refused": True}, "거절됐거나"),
        ({"stocks": (), "notices": ()}, "이 전략이 산 주식이 없어서 팔 것이 없어요"),
        # Nothing in the records blocked a sale, so the answer does not claim to know why.
        ({"stocks": (StockShares(symbol="KRX:005930", bought=D(10), guarded=D(10), reason=None),), "notices": ()}, "막혔다는 기록은 없어요"),
    ],
)
def test_a_missing_sale_is_explained_from_the_records(patch: dict[str, Any], words: str) -> None:
    assert words in why_not_sold(_report(_strategy(**patch)))


def test_a_full_stop_comes_first_and_a_named_stock_narrows_the_answer() -> None:
    assert why_not_sold(_report(_strategy(), halted=True)).index("전체 정지") < 60
    other = StockShares(symbol="KRX:000660", bought=D(3), guarded=D(3), reason=None)
    both = _report(_strategy(stocks=(*_strategy().stocks, other)))
    assert "KRX:005930" not in guarded_answer(both.about("하이닉스는 몇 주 지켜?", None))
    assert "KRX:000660" not in guarded_answer(both.about("삼성전자는 몇 주 지켜?", None))


async def test_the_chat_answers_from_the_records_without_a_model(client: Client) -> None:
    http, _, _ = client
    await http.post("/schedules", json=schedule("shared", confirm_outside_trading=True))
    for message, words in (("내 주식 몇 주를 지켜 줘?", "전략이 지키는 주식"), ("왜 안 팔았어?", "팔지 않은 이유")):
        turn = (await http.post("/copilot/turn", json={"message": message, "locale": "ko", "page": "/"})).json()
        assert words in turn["reply_text"] and not turn["llm_used"]
        assert "`shared`" in turn["reply_text"] and KR.canonical not in turn["reply_text"]
        assert turn["tool_calls"][0]["tool"] == "get_strategy_shares"


# --- What the record of a run says ---------------------------------------------------


async def _last_receipt(desk: Desk) -> tuple[str, str | None]:
    [receipt, *_] = await desk.store.list_receipts(workflow_id="wf", limit=1)
    return receipt.outcome.value, receipt.reason_params.get("detail")


async def test_the_record_of_a_waiting_sale_does_not_say_that_the_rule_was_not_met(desk: Desk) -> None:
    await bought(desk)
    await wants_out(desk)
    desk.world.list_lag = timedelta(minutes=5)
    desk.world.outside_order(OrderSide.BUY, 5)
    desk.world.now += timedelta(minutes=5, seconds=-1)
    await desk.run("wf")
    assert await _last_receipt(desk) == ("hold_position_unchanged", "account_not_explained")


async def test_the_record_of_a_withheld_sale_does_not_call_it_an_order(desk: Desk) -> None:
    await bought(desk)
    await open_sale(desk)
    await desk.engine.request_cancel((await desk.sale("wf")).idempotency_key, now_utc=desk.world.now)
    for _ in range(3):
        await desk.loop(301)
    assert await _last_receipt(desk) == ("hold_position_unchanged", "sale_withheld")


def test_advice_about_shares_names_only_what_the_screens_offer() -> None:
    """The model sent the owner to a button that stands on the screen only while shares are in doubt."""
    nothing = _strategy(stocks=())
    said = protect_answer(_report(nothing))
    assert "이 전략이 산 주식만 판다" in said and "내 주식 수 알려주기" not in said
    advice = "이 5주는 '내 주식 수 알려주기'로 알려 주세요."
    assert names_a_missing_button(advice, _report(nothing)) and names_a_missing_button(advice, None)
    doubted = StockShares(symbol="KRX:005930", bought=Decimal(10), guarded=Decimal(4), reason="outside_sale")
    assert not names_a_missing_button(advice, _report(_strategy(stocks=(doubted,))))
    assert not names_a_missing_button("비중을 10%로 바꿔 보세요.", None)


def test_a_strategy_without_shares_says_so_first() -> None:
    said = why_not_sold(_report(_strategy(stocks=())))
    assert "이 전략이 산 주식이 없어서 팔 것이 없어요" in said.split("\n- ")[1]
