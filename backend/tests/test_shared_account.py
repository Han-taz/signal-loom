"""An account that another program trades too: stops work, nothing is sold twice, nobody else's is sold.

The scenarios are the attacks of an independent review. The random histories are in
`tests/shared_account.py`, with the command that runs thousands of them.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from app.db.store import StateStore
from app.domain.errors import RiskRejectedError
from app.domain.models import MarketOrderSpec, OrderIntent, OrderSide, OrderStatus, Symbol
from app.engine import execution
from app.engine.execution import MAX_ORDERS_A_DAY, ExecutionEngine
from app.scheduler import portfolio, service
from app.scheduler.ownership import OwnershipService
from app.scheduler.service import StrategyBusyError, StrategyScheduler
from app.scheduler.strategy_shares import ShareBook
from app.workflow.models import WorkflowGraph
from app.workflow.registry import StrategyHolding
from tests.shared_account import (
    DAYS,
    KR,
    OTHER,
    US,
    Desk,
    Violation,
    desk_at,
    play,
    state_shares,
    strategy,
)

D = Decimal
BUY, SELL = OrderSide.BUY, OrderSide.SELL
OUT = "99999999"  # The rule wants out below this price, so always.


@pytest.fixture
async def desk(request: pytest.FixtureRequest) -> AsyncIterator[Desk]:
    async with desk_at(getattr(request, "param", US)) as found:
        yield found


async def bought(desk: Desk, quantity: int = 10, **options: Any) -> None:
    """The strategy "wf" bought yesterday."""
    await desk.use(strategy("wf", desk.world.symbol, quantity=quantity, **options))
    await desk.run("wf")
    await desk.loop()
    assert desk.world.owned["wf"] == quantity
    desk.world.next_day(DAYS[1])


async def wants_out(desk: Desk, **options: Any) -> None:
    await desk.use(strategy("wf", desk.world.symbol, hold_above=OUT, **options))


async def open_sale(desk: Desk) -> None:
    """A sale at 97 that waits, while the price has fallen to 90."""
    await wants_out(desk)
    desk.world.liquid = False
    await desk.run("wf")
    desk.world.move("90")


def left(desk: Desk) -> tuple[int, int]:
    """Shares of the strategy and of the other program."""
    desk.check()
    return int(desk.world.owned["wf"]), int(desk.world.owned[OTHER])


# --- 1. Others move the average cost ----------------------------------------


@pytest.mark.parametrize("desk", [KR], indirect=True)
@pytest.mark.parametrize(
    ("trades", "sold"),
    [
        ([], 10), ([(BUY, "95000")], 10), ([(BUY, "66000"), (BUY, "95000")], 10),
        # Whose five were sold? If they were this strategy's, the five that are left are not.
        ([(BUY, "80000"), (SELL, "80000")], 5), ([(BUY, "66000"), (SELL, "70000")], 5),
    ],
)  # fmt: skip
async def test_the_stop_fires_whatever_the_other_program_paid(
    desk: Desk, trades: list[tuple[OrderSide, str]], sold: int
) -> None:
    desk.world.move("70000")
    await bought(desk, guard={"stop_loss_pct": "0.05"})
    for side, price in trades:
        desk.world.outside_order(side, 5, price=price)
    others = int(desk.world.owned[OTHER])
    desk.world.move("60000")
    summary = await desk.run("wf")
    assert left(desk) == (10 - sold, others)
    told = [e.details for e in desk.alerts.events if e.kind == "shares_not_protected"]
    disputed = f"shares_disputed:{KR.canonical}" in summary.notices
    assert (disputed, len(told)) == (sold < 10, int(sold < 10)), "the owner knows at once"


# --- 7. What is a split ------------------------------------------------------


@pytest.mark.parametrize("desk", [KR], indirect=True)
async def test_a_few_shares_beside_a_large_position_are_no_split(desk: Desk) -> None:
    desk.world.move("1000")
    await bought(desk, 600, guard={"stop_loss_pct": "0.05"})
    desk.world.outside_order(BUY, 5)
    desk.world.move("900")
    await desk.run("wf")
    assert left(desk) == (0, 5)


@pytest.mark.parametrize("history", [True, False])
async def test_a_real_split_is_followed(desk: Desk, history: bool) -> None:
    """Also beside another program's shares. Without a price history nobody guesses one."""
    await bought(desk, guard={"stop_loss_pct": "0.05"})
    desk.world.outside_order(BUY, 7)
    await desk.loop(300)
    if not history:
        desk.world.faults = {"bars"}
    desk.world.next_day(DAYS[2], split=5)
    await desk.run("wf")
    assert left(desk) == (50, 35), "the price fell by the split only"
    desk.world.move("18")
    for _ in range(4):
        await desk.loop(150)
    assert left(desk) == ((0, 35) if history else (50, 35))
    assert ("shares_not_protected" in desk.kinds()) is not history
    if not history:
        # The owner says so, and the stop works again.
        desk.world.move("20")
        await state_shares(desk, "wf", 50)
        await desk.loop(300)
        assert left(desk) == (50, 35), "fifty for the money that ten had cost"
        desk.world.move("18")
        await desk.loop(300)
        assert left(desk) == (0, 35)


async def test_shares_a_person_sold_do_not_come_back_with_the_next_purchase(desk: Desk) -> None:
    """All ten were sold in the broker's own app. Ten bought there later are the person's."""
    await bought(desk)
    await wants_out(desk)
    desk.world.outside_order(SELL, 10, shares_of="wf")
    await desk.loop(300)
    desk.world.outside_order(BUY, 10)
    await desk.loop(300)
    await desk.loop(660)
    assert left(desk) == (0, 10)


# --- 2, 6, 9. Ending a sale that cannot fill ----------------------------------


@pytest.mark.parametrize("first", ["another path settles it", "the planned run", "full stop"])
async def test_an_ended_sale_is_never_sold_twice(desk: Desk, first: str) -> None:
    await bought(desk)
    desk.world.outside_order(BUY, 10)
    await open_sale(desk)
    desk.world.now += timedelta(minutes=2)
    await desk.engine.follow_up_exits(now_utc=desk.world.now)
    assert desk.world.ours[1].cancelled_by == "app"
    desk.world.now += timedelta(minutes=2)
    if first == "full stop":
        await desk.store.set_kill_switch(active=True, reason="user")
        await desk.loop()
        await desk.store.set_kill_switch(active=False)
    if first != "the planned run":
        await desk.engine.reconcile_open_orders(now_utc=desk.world.now)
    desk.world.liquid = True
    await desk.run("wf")
    for _ in range(4):
        await desk.loop(60)
    assert left(desk) == (0, 10)


@pytest.mark.parametrize("interval", [300, 86400])
async def test_a_full_stop_between_cancel_and_sale_only_delays_it(desk: Desk, interval: int) -> None:
    """Also for a strategy that runs once a day and would otherwise wait until tomorrow."""
    await bought(desk)
    await desk.use(strategy("wf", US, hold_above=OUT), interval=interval)
    desk.world.liquid = False
    await desk.run("wf")
    desk.world.move("90")
    await desk.loop(61)
    await desk.store.set_kill_switch(active=True, reason="user")
    await desk.loop(61)
    await desk.loop(61)
    assert left(desk) == (10, 0) and len(desk.world.ours) == 2
    await desk.store.set_kill_switch(active=False)
    desk.world.liquid = True
    await desk.loop(20)
    assert left(desk) == (0, 0)


async def test_a_list_that_lags_behind_the_fills_sells_nothing_of_others(desk: Desk) -> None:
    """The list says cancelled with nothing filled. Five of ten had sold already."""
    await bought(desk)
    desk.world.outside_order(BUY, 5)
    await desk.loop(5)
    desk.world.now += timedelta(minutes=5)
    await wants_out(desk)
    desk.world.liquid = False
    desk.world.list_lag = timedelta(seconds=40)
    await desk.run("wf")
    desk.world.now += timedelta(seconds=61)
    desk.world.match(5)
    desk.world.move("90")
    desk.world.liquid = True
    for _ in range(6):
        await desk.loop(20)
    assert left(desk) == (0, 5)
    assert [int(p.quantity) for p in desk.world.ours if p.side is SELL] == [10, 5]


async def test_a_falling_price_is_chased_one_sale_at_a_time(desk: Desk) -> None:
    await bought(desk)
    await open_sale(desk)
    for _ in range(12):
        desk.world.move(desk.world.price * D("0.95"))
        await desk.loop(61)
    sales = [p for p in desk.world.ours if p.side is SELL]
    assert 3 <= len(sales) <= 7
    desk.world.liquid = True
    for _ in range(8):  # After three misses the next sale comes a few minutes later.
        await desk.loop(61)
    assert left(desk) == (0, 0)


async def test_two_strategies_leave_the_shares_of_the_other_program(desk: Desk) -> None:
    desk.world.outside_order(BUY, 5)
    for name, quantity in (("wf", 10), ("two", 7)):
        await desk.use(strategy(name, US, quantity=quantity))
        await desk.run(name)
    await desk.loop()
    desk.world.next_day(DAYS[1])
    desk.world.now += timedelta(minutes=5)
    desk.world.liquid = False
    for name in ("wf", "two"):
        await desk.use(strategy(name, US, hold_above=OUT))
        await desk.run(name)
    assert len(desk.world.ours) == 4
    desk.world.move("90")
    desk.world.liquid = True
    for _ in range(6):
        await desk.loop(61)
    assert left(desk) == (0, 5) and desk.world.owned["two"] == 0


@pytest.mark.parametrize("desk", [KR], indirect=True)
async def test_a_stock_without_buyers_is_offered_once_a_day(desk: Desk) -> None:
    await bought(desk)
    await wants_out(desk)
    desk.world.liquid = False
    for _ in range(5):
        await desk.loop(300)
    assert len(desk.world.ours) == 2 and "exit_unfilled" in desk.kinds()
    desk.world.next_day(DAYS[2])
    # The next morning the list calls it cancelled. The end of the session did that, not a person.
    desk.world.ours[-1].cancelled_by = "exchange"
    desk.world.liquid = True
    await desk.loop()
    await desk.loop(300)
    assert left(desk) == (0, 0) and "sale_withheld" not in desk.kinds()


@pytest.mark.parametrize("desk", [KR], indirect=True)
async def test_a_sale_in_the_closing_auction_raises_no_alarm(desk: Desk) -> None:
    await bought(desk)
    await wants_out(desk)
    desk.world.now += timedelta(hours=6, minutes=20)  # 15:21
    desk.world.liquid = False
    await desk.run("wf")
    await desk.loop(240)
    assert "exit_unfilled" not in desk.kinds()
    await desk.loop(360)  # 15:31 and still nothing sold
    assert "exit_unfilled" in desk.kinds()


# --- 3. A person cancels the sale --------------------------------------------


async def test_a_sale_a_person_cancelled_here_is_not_repeated_today(desk: Desk) -> None:
    """At the worst moment: while the engine reads the price to decide about the same order."""
    await bought(desk)
    await open_sale(desk)
    sale = await desk.sale("wf")

    async def cancel() -> None:
        await desk.engine.request_cancel(sale.idempotency_key, now_utc=desk.world.now)
        desk.world.person_cancelled(desk.world.ours[-1])

    desk.world.meanwhile = {"quote": cancel}
    for _ in range(8):
        await desk.loop(100)
    assert left(desk) == (10, 0) and len(desk.world.ours) == 2
    assert "sale_withheld" in desk.kinds()
    assert (await desk.store.get_schedule("wf") or {})["notices"] == ["sale_withheld:NASDAQ:AAPL"]
    # The next session, or the person, permits it again.
    desk.world.liquid = True
    desk.world.withheld.clear()
    await desk.run("wf", by_hand=True)
    assert left(desk) == (0, 0)


@pytest.mark.parametrize("interval", [300, 86400])
@pytest.mark.parametrize("desk", [KR, US], indirect=True)
async def test_a_sale_cancelled_outside_the_app_goes_out_again(desk: Desk, interval: int) -> None:
    """The other program cancels all orders, or the exchange does. That decides nothing about a stop."""
    await bought(desk)
    await desk.use(strategy("wf", desk.world.symbol, hold_above=OUT), interval=interval)
    desk.world.liquid = False
    await desk.run("wf")
    desk.world.cancel_outside(desk.world.ours[-1])
    desk.world.liquid = True
    for _ in range(4):
        await desk.loop(61)
    assert left(desk) == (0, 0)
    assert "sale_cancelled_elsewhere" in desk.kinds() and "sale_withheld" not in desk.kinds()


async def test_a_program_that_cancels_every_sale_is_not_fought_all_day(desk: Desk) -> None:
    await bought(desk)
    await wants_out(desk)
    desk.world.liquid = False
    for _ in range(80):
        await desk.loop(120)
        for placed in desk.world.ours:
            if placed.rest:
                desk.world.cancel_outside(placed)
    sales = [p for p in desk.world.ours if p.side is SELL]
    assert 5 <= len(sales) <= 8
    assert [e.kind for e in desk.alerts.events].count("sale_given_up") == 1
    assert (await desk.store.get_schedule("wf") or {})["notices"] == ["sale_given_up:NASDAQ:AAPL"]
    desk.world.next_day(DAYS[2])
    desk.world.liquid = True
    await desk.loop(300)
    assert left(desk) == (0, 0)


async def test_a_stop_still_works_after_a_person_cancelled_a_rule_exit(desk: Desk) -> None:
    await bought(desk)
    guard = {"stop_loss_pct": "0.08"}
    await wants_out(desk, guard=guard)
    desk.world.liquid = False
    await desk.run("wf")
    await desk.engine.request_cancel((await desk.sale("wf")).idempotency_key, now_utc=desk.world.now)
    desk.world.person_cancelled(desk.world.ours[-1])
    desk.world.move("95")
    await desk.loop(61)
    await desk.loop(300)
    assert left(desk) == (10, 0)
    desk.world.liquid = True
    desk.world.move("91")
    await desk.loop(300)
    assert left(desk) == (0, 0)


async def test_cancelling_a_sale_the_engine_just_ended_keeps_the_shares(desk: Desk) -> None:
    await bought(desk)
    await open_sale(desk)
    await desk.loop(61)
    sale = await desk.sale("wf")
    assert sale.status is OrderStatus.CANCELLED
    await desk.engine.request_cancel(sale.idempotency_key, now_utc=desk.world.now)
    for _ in range(6):
        await desk.loop(61)
    assert left(desk) == (10, 0)


# --- 4. A falling market -------------------------------------------------------


@pytest.mark.parametrize("wait", [0, 3, None])
async def test_a_stop_ends_the_buying_of_its_session(desk: Desk, wait: int | None) -> None:
    guard: dict[str, Any] = {"stop_loss_pct": "0.02"}
    if wait is not None:
        guard["reentry_cooldown_bars"] = wait
    await desk.use(strategy("wf", US, guard=guard))
    for _ in range(20):
        await desk.loop(300)
        desk.world.move(desk.world.price * D("0.97"))
    assert [p.side for p in desk.world.ours] == [BUY, SELL]
    desk.world.next_day(DAYS[1])
    await desk.loop(300)
    assert len(desk.world.ours) == (3 if wait == 0 else 2)


async def test_a_strategy_gone_wild_stops_buying_but_still_sells(desk: Desk) -> None:
    def order(number: int, side: OrderSide, quantity: int = 1) -> OrderIntent:
        return OrderIntent(
            strategy_id="wf", run_id=f"sc-{number}", symbol=US, side=side, quantity=D(quantity),
            spec=MarketOrderSpec(), reference_price=desk.world.price, created_at_utc=desk.world.now,
        )  # fmt: skip

    for number in range(MAX_ORDERS_A_DAY):
        await desk.engine.process_intent(order(number, BUY), now_utc=desk.world.now)
    for number in (100, 101):
        with pytest.raises(RiskRejectedError, match="strategy_daily_order_cap"):
            await desk.engine.process_intent(order(number, BUY), now_utc=desk.world.now)
    assert [event.kind for event in desk.alerts.events].count("strategy_order_cap") == 1
    await desk.engine.process_intent(order(102, SELL, MAX_ORDERS_A_DAY), now_utc=desk.world.now)
    assert left(desk) == (0, 0)


# --- 8. Two runs at once -------------------------------------------------------


@pytest.mark.parametrize("processes", [1, 2])
@pytest.mark.parametrize("out", [True, False])
async def test_two_runs_of_a_strategy_trade_once(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, processes: int, out: bool
) -> None:
    """Two schedules, or "run now" during a planned run, or an old version during a deployment."""
    monkeypatch.setattr("app.scheduler.service._LEASE_WAIT_SECONDS", 5)
    if out:
        await bought(desk)
        desk.world.outside_order(BUY, 10)
    graph = strategy("wf", US, hold_above=OUT if out else "1")
    await desk.use(graph, schedule="s1")
    await desk.use(graph, schedule="s2")
    first, second = desk.scheduler, desk.scheduler
    if processes == 2:
        second = Desk(desk.world, desk._store).scheduler
    now = desk.world.now
    await asyncio.gather(
        first.execute_schedule("s1", now_utc=now),
        second.execute_schedule("s2", now_utc=now, by_hand=True),
    )
    assert left(desk) == ((0, 10) if out else (10, 0))


async def test_a_run_waits_for_a_dead_process_only_until_its_lease_ends(desk: Desk) -> None:
    await bought(desk)
    assert await desk.store.take_lease("wf", "a process that died", seconds=60)
    with pytest.raises(StrategyBusyError):
        await desk.run("wf")
    desk.world.now += timedelta(seconds=61)
    assert (await desk.run("wf")).status == "completed"


async def test_a_purchase_that_the_broker_never_settles_raises_an_alarm(desk: Desk) -> None:
    """The list fails all day. The shares may be the other program's, so they stay, and not silently."""
    await desk.use(strategy("wf", US))
    await desk.run("wf")
    desk.world.next_day(DAYS[1])
    desk.world.faults = {"list"}
    await wants_out(desk)
    for _ in range(3):
        await desk.loop(200)
    assert left(desk) == (10, 0) and "order_unsettled" in desk.kinds()
    desk.world.faults = set()
    await desk.loop(300)
    assert left(desk) == (0, 0)


async def test_a_second_open_sale_is_refused_by_the_database(desk: Desk) -> None:
    await bought(desk)
    desk.world.outside_order(BUY, 10)
    await open_sale(desk)
    late = OrderIntent(
        strategy_id="wf", run_id="sc-late", symbol=US, side=SELL, quantity=D(10),
        spec=MarketOrderSpec(), reference_price=D(90), created_at_utc=desk.world.now,
    )  # fmt: skip
    for guard in (desk.engine.sale_guard, None):
        desk.engine.sale_guard = guard
        with pytest.raises(RiskRejectedError, match="sale_already_open"):
            await desk.engine.process_intent(late, now_utc=desk.world.now)


async def test_a_refused_exit_of_a_daily_strategy_is_asked_again_the_same_day(desk: Desk) -> None:
    await bought(desk)
    await desk.use(strategy("wf", US, hold_above=OUT), interval=86400)
    desk.world.faults = {"refuse"}
    await desk.run("wf")
    assert left(desk) == (10, 0)
    for _ in range(60):
        await desk.loop(120)
    refused = [o for o in await desk.store.list_orders() if o.status is OrderStatus.REJECTED]
    assert 2 <= len(refused) <= 8, "not at every turn and not all day"
    desk.world.next_day(DAYS[2])
    desk.world.now += timedelta(hours=3)
    await desk.loop()
    desk.world.faults = set()
    await desk.loop(301)
    assert left(desk) == (0, 0)


async def test_a_proposal_from_before_another_sale_cannot_sell(desk: Desk) -> None:
    await bought(desk)
    desk.world.outside_order(BUY, 10)
    await wants_out(desk)
    await desk.store.execute_autocommit("UPDATE strategy_schedules SET execution_policy = 'APPROVAL_REQUIRED'")
    await desk.run("wf")
    [proposal] = await desk.store.list_pending_approvals()
    desk.world.now += timedelta(minutes=5)
    await desk.store.execute_autocommit("UPDATE strategy_schedules SET execution_policy = 'AUTO'")
    await desk.run("wf")
    with pytest.raises(RiskRejectedError, match="holding_changed_since_proposal"):
        await desk.engine.approve_pending_order(proposal.approval_id, now_utc=desk.world.now)
    assert left(desk) == (0, 10)


# --- 10. A sale without an answer ------------------------------------------------


@pytest.mark.parametrize("desk", [KR, US], indirect=True)
@pytest.mark.parametrize("arrived", [True, False])
async def test_a_sale_without_an_answer_settles_itself_within_minutes(desk: Desk, arrived: bool) -> None:
    await bought(desk)
    desk.world.outside_order(BUY, 10)
    await wants_out(desk)
    desk.world.faults = {"submit answer" if arrived else "submit lost"}
    desk.world.liquid = arrived
    await desk.run("wf")
    assert "order_unknown_submit" in desk.kinds(), "told at once"
    desk.world.faults, desk.world.liquid = set(), True
    await desk.loop(60)
    assert len(desk.world.ours) == (2 if arrived else 1), "not repeated while nobody knows"
    # The list gets six minutes to show it. Its slowest answer so far took five.
    for _ in range(7):
        await desk.loop(61)
    assert left(desk) == (0, 10)


@pytest.mark.parametrize("desk", [KR], indirect=True)
async def test_shares_missing_from_the_account_contradict_an_empty_list(desk: Desk) -> None:
    """The broker sold the shares and does not list the order yet."""
    await bought(desk)
    desk.world.outside_order(BUY, 10)
    await wants_out(desk)
    desk.world.faults = {"submit answer"}
    await desk.run("wf")
    desk.world.faults = set()
    hidden = desk.world.book.pop()
    for _ in range(6):
        await desk.loop(61)
    assert (await desk.sale("wf")).status is OrderStatus.UNKNOWN_SUBMIT
    desk.world.book.append(hidden)
    await desk.loop(61)
    assert (await desk.sale("wf")).status is OrderStatus.FILLED
    assert left(desk) == (0, 10)


# --- 5, 11, 12. The upgrade -------------------------------------------------------


async def test_an_open_limit_sale_of_the_old_version_is_followed_up(desk: Desk) -> None:
    """It has no mode and lies above the price."""
    await bought(desk)
    desk.world.outside_order(BUY, 10)
    await open_sale(desk)
    await desk.store.execute_autocommit("UPDATE orders SET mode = NULL")
    desk.world.liquid = True
    for _ in range(4):
        await desk.loop(61)
    assert left(desk) == (0, 10)


async def _upgraded(path: Path, graph: WorkflowGraph) -> StateStore:
    """A database whose strategy was saved before the setting existed."""
    store = StateStore(path)
    await store.open()
    await store.save_workflow(
        workflow_id=graph.id, name="내 전략", schema_version=1, graph_json=graph.model_dump_json()
    )
    await store.execute_autocommit("ALTER TABLE workflows DROP COLUMN own_shares_json")
    await store.close()
    await store.open()
    return store


async def test_the_upgrade_turns_the_setting_on_and_keeps_the_graph_readable(tmp_path: Path) -> None:
    store = await _upgraded(tmp_path / "old.db", strategy("wf", US, own=None))
    try:
        async def setting() -> object:
            graph = WorkflowGraph.model_validate_json(await store.get_workflow_json("wf") or "")
            return graph.node_map()["size"].config["own_shares_only"]

        async def raw() -> str:
            [row] = await store.fetch_all("SELECT graph_json FROM workflows")
            return str(row["graph_json"])

        assert await setting() is True
        assert "own_shares_only" not in await raw(), "a1a4ff0 refuses to run a graph with this key"
        assert await store.list_own_shares_upgrades(untold_only=True) == {"wf": "내 전략"}
        await store.mark_own_shares_told(["wf"])
        assert await store.list_own_shares_upgrades(untold_only=True) == {}
        off = strategy("wf", US, own=False)
        await store.save_workflow(
            workflow_id="wf", name="내 전략", schema_version=1, graph_json=off.model_dump_json()
        )
        await store.close()
        await store.open()
        assert await setting() is False, "the user's choice survives a restart"
        assert "own_shares_only" not in await raw()
        assert await store.list_own_shares_upgrades() == {}
    finally:
        await store.close()


@pytest.mark.parametrize("by_upgrade", [True, False])
async def test_a_strategy_says_that_it_no_longer_guards_shares_bought_by_hand(
    desk: Desk, by_upgrade: bool
) -> None:
    await desk.use(strategy("wf", US, hold_above=OUT, guard={"stop_loss_pct": "0.05"}))
    if by_upgrade:
        await desk.store.execute_autocommit(
            "UPDATE workflows SET own_shares_json = json_set(own_shares_json, '$.by_upgrade', json('true'))"
        )
    desk.world.outside_order(BUY, 10)
    desk.world.owned["wf"] = D(0)
    await desk.scheduler.recover()
    await desk.scheduler.recover()
    desk.world.move("80")
    await desk.loop()
    await desk.loop(300)
    notices = (await desk.store.get_schedule("wf") or {})["notices"]
    assert notices == (["hand_bought_shares_not_guarded:NASDAQ:AAPL"] if by_upgrade else [])
    # The evening runs do not read the rule, and must not take the notice away.
    desk.world.now += timedelta(hours=9)
    skipped = await desk.run("wf")
    assert skipped.status == "skipped_market_closed"
    assert (await desk.store.get_schedule("wf") or {})["notices"] == notices
    kinds = [event.kind for event in desk.alerts.events]
    assert kinds.count("own_shares_turned_on") == kinds.count("hand_bought_shares_not_guarded") == int(by_upgrade)
    assert left(desk) == (0, 10)


# --- Random histories -------------------------------------------------------------


@pytest.mark.parametrize("seed", range(40))
async def test_random_histories_on_a_shared_account(seed: int) -> None:
    await play(seed)


# Each entry puts one defect of the first version back. `uv run python -m tests.shared_account` finds
# seeds with it; the test keeps one that shows it, so the histories stay able to fail.


def _cost_must_match(patch: pytest.MonkeyPatch) -> None:
    """1. No sale when the average cost is more than 1% off what the orders say, and nobody is told."""
    real = portfolio.strategy_holding

    def holding(book: ShareBook, orders: Any, **options: Any) -> StrategyHolding:
        found = real(book, orders, **options)
        paid = book.average(options["strategy_id"])
        off = options["held"] > found.quantity > 0 and paid is not None
        return StrategyHolding(D(0)) if off else found

    patch.setattr(portfolio, "strategy_holding", holding)


def _engine_sends_the_rest(patch: pytest.MonkeyPatch) -> None:
    """2. The engine sells the rest of an ended sale itself, beside the strategy."""
    real = ExecutionEngine.follow_up_exits

    async def follow_up(self: ExecutionEngine, *, now_utc: Any = None) -> int:
        for old in await self._store.list_unfinished_exits(mode=self._broker.mode, since=now_utc - timedelta(hours=9)):
            if old.status is OrderStatus.CANCELLED:
                await self._store.mark_decided_again(old.idempotency_key)
                await self.process_intent(OrderIntent(
                    strategy_id=old.strategy_id, run_id=f"rx-{old.idempotency_key[:40]}", symbol=old.symbol,
                    side=SELL, quantity=old.quantity - old.filled_qty, spec=MarketOrderSpec(),
                    reference_price=old.reference_price or D(1), created_at_utc=now_utc,
                ), now_utc=now_utc)  # fmt: skip
        return await real(self, now_utc=now_utc)

    async def nothing(self: StrategyScheduler, **_: Any) -> list[Any]:
        return []

    # Another path reads the final fill and the planned run comes first.
    async def loop(self: Desk, seconds: float = 0) -> None:
        self.world.now += timedelta(seconds=seconds)
        self.world.quote_seen()
        for work in (self.engine.reconcile_open_orders, self.scheduler.tick_due_schedules,
                     self.engine.follow_up_exits):  # fmt: skip
            with contextlib.suppress(Exception):
                await work(now_utc=self.world.now)
        self.check()

    patch.setattr(ExecutionEngine, "follow_up_exits", follow_up)
    patch.setattr(StrategyScheduler, "finish_exits", nothing)
    patch.setattr(Desk, "loop", loop)


def _cancelled_sales_repeat(patch: pytest.MonkeyPatch) -> None:
    """3. Who cancelled a sale does not matter."""
    patch.setattr(service, "is_cancelled_here", lambda order: False)


def _buys_back_at_once(patch: pytest.MonkeyPatch) -> None:
    """4. A wait of 0 permits a purchase right after a stop."""

    async def never(self: portfolio.RecordedPortfolio, symbol: Symbol, strategy_id: str) -> None:
        return None

    patch.setattr(portfolio.RecordedPortfolio, "last_protective_exit_bar_utc", never)


def _first_list_is_final(patch: pytest.MonkeyPatch) -> None:
    """6. The first list that calls an order cancelled settles its fills. The account was not asked."""
    patch.setattr(execution, "_CANCEL_SETTLE_TIME", timedelta(0))
    _the_account_is_not_asked(patch)


def _any_count_is_a_split(patch: pytest.MonkeyPatch) -> None:
    """7. A usual multiple of the shares means a split, also without a price history."""
    real = portfolio.expected_change

    def guess(look: Any, listed: Any, **options: Any) -> Any:
        return real(look, listed, **{**options, "splits": {D("0.5"), D("1.5"), D(2), D(3), D(4), D(5)}})

    patch.setattr(portfolio, "expected_change", guess)
    patch.setattr("app.scheduler.strategy_shares._COST_ROUNDING", D("0.6"))


def _runs_overlap(patch: pytest.MonkeyPatch) -> None:
    """8. No lock around a strategy, and no check when an order is stored."""

    @contextlib.asynccontextmanager
    async def unlocked(self: StrategyScheduler, strategy_id: str) -> AsyncIterator[str]:
        yield ""

    real = StateStore.insert_order

    async def insert(self: StateStore, record: Any, **_: Any) -> bool:
        return await real(self, record)

    patch.setattr(StrategyScheduler, "_only_run_of", unlocked)
    patch.setattr(StateStore, "insert_order", insert)
    _an_old_decision_sells(patch)


def _nobody_finishes(patch: pytest.MonkeyPatch) -> None:
    """9. A sale that a full stop interrupted waits for the next planned run."""

    async def nothing(self: StrategyScheduler, **_: Any) -> list[Any]:
        return []

    patch.setattr(StrategyScheduler, "finish_exits", nothing)


def _unanswered_sales_stay(patch: pytest.MonkeyPatch) -> None:
    """10. Only the operator can close a sale that never reached the broker."""

    async def never(self: ExecutionEngine, *_: Any) -> bool:
        return False

    patch.setattr(ExecutionEngine, "_never_arrived", never)


# The defects that the second review found.


def _outside_sales_take_outside_shares(patch: pytest.MonkeyPatch) -> None:
    """11. A sale by hand counts against the other program as long as that has shares."""
    patch.setattr(ShareBook, "_take", lambda self, quantity, but=None: None)


def _an_old_decision_sells(patch: pytest.MonkeyPatch) -> None:
    """12. An approval, or a run that took long, sells what it computed then."""

    async def as_asked(self: OwnershipService, intent: OrderIntent, *_: Any, **__: Any) -> Decimal:
        return intent.quantity

    patch.setattr(OwnershipService, "limit", as_asked)


def _others_cancel_for_the_owner(patch: pytest.MonkeyPatch) -> None:
    """13. A cancellation by the exchange or another program withholds the stop for the day."""
    patch.setattr(service, "is_cancelled_here", lambda order: order.status is OrderStatus.CANCELLED)

    async def nothing(self: StateStore, **_: Any) -> list[Any]:
        return []

    patch.setattr(StateStore, "list_unfinished_exits", nothing)


def _nobody_is_told(patch: pytest.MonkeyPatch) -> None:
    """14. Shares that no stop protects are nobody's business."""

    async def silence(self: OwnershipService, *_: Any, **__: Any) -> None:
        return None

    patch.setattr(OwnershipService, "report", silence)


def _the_account_is_not_asked(patch: pytest.MonkeyPatch) -> None:
    """15. A change of the account that the list does not explain is ignored."""
    real = portfolio.expected_change

    def believe(*args: Any, **options: Any) -> Any:
        return replace(real(*args, **options), explained=True)

    patch.setattr(portfolio, "expected_change", believe)


# The defects that the third review found, and the one that their repair could bring.


def _a_dividend_is_a_loss(patch: pytest.MonkeyPatch) -> None:
    """16. New shares without an order make the strategy's own shares doubtful."""
    patch.setattr(portfolio._Owners, "alone", property(lambda self: False))


def _everybody_is_alone(patch: pytest.MonkeyPatch) -> None:
    """17. The rules for a stock that nobody else trades hold for every stock."""
    patch.setattr(portfolio._Owners, "alone", property(lambda self: True))


DEFECTS: list[tuple[Callable[[pytest.MonkeyPatch], None], tuple[int, ...]]] = [
    (_cost_must_match, (7, 9)), (_engine_sends_the_rest, (27, 521)), (_cancelled_sales_repeat, (219, 288)),
    (_buys_back_at_once, (88, 114)), (_first_list_is_final, (2, 5)), (_any_count_is_a_split, (25, 48)),
    # Runs that really overlap take turns differently each time, so these get more chances.
    (_runs_overlap, (11, 108, 116)), (_nobody_finishes, (15, 55)),
    (_unanswered_sales_stay, (100, 184)), (_outside_sales_take_outside_shares, (0, 1)),
    (_an_old_decision_sells, (11, 108, 116)), (_others_cancel_for_the_owner, (15, 99)),
    (_nobody_is_told, (1, 8)), (_the_account_is_not_asked, (2, 5)),
    (_a_dividend_is_a_loss, (7, 24)), (_everybody_is_alone, (259, 438, 539)),
]  # fmt: skip


@pytest.mark.parametrize(("defect", "seeds"), DEFECTS, ids=lambda value: getattr(value, "__name__", ""))
async def test_the_histories_find_each_defect_that_was_fixed(
    monkeypatch: pytest.MonkeyPatch, defect: Callable[[pytest.MonkeyPatch], None], seeds: tuple[int, ...]
) -> None:
    defect(monkeypatch)
    with pytest.raises(Violation):
        for seed in seeds:
            await play(seed)
