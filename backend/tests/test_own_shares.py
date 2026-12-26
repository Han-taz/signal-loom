"""`own_shares_only`: a strategy counts, protects and sells what it bought, and nothing else."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from app.backtest.engine import BacktestEngine
from app.domain.models import OrderSide, Symbol, TradingMode
from app.workflow.compiler import compile_strategy_spec, decompile_workflow_to_spec
from app.workflow.dna_parser import compile_sentence
from app.workflow.models import ExecutionPolicy
from app.workflow.patch_ops import AddNodeOp, build_workflow
from app.workflow.runner import WorkflowRunner
from tests.quant_samples import walk
from tests.test_formula_and_volatility_nodes import bars
from tests.test_protective_sells_when_data_fails import (
    Chain,
    FailureDesk,
    graph,
    guarded,
    price,
    when,
)
from tests.test_trailing_stop_safety import MONDAY, THURSDAY, opening
from tests.test_trailing_stop_simulation import KR

D = Decimal
BUY, SELL = OrderSide.BUY, OrderSide.SELL


def owned(chain: Chain, on: bool) -> Chain:
    return [
        (i, t, {**c, "own_shares_only": on} if t == "position_sizer" else c) for i, t, c in chain
    ]


@pytest.fixture
async def desk(tmp_path: Path) -> AsyncIterator[FailureDesk]:
    """The strategy "two" bought 9 at 100 on Thursday. Its rule is set by each test."""
    found = FailureDesk(tmp_path / "s.db", graph(guarded(KR, stop_loss_pct="0.05")))
    async with found.open():
        found.price(KR, opening(KR, THURSDAY), "100")
        yield found


async def use(desk: FailureDesk, *chains: Chain) -> None:
    desk.strategy = graph(*chains)
    await desk.app.store.save_workflow(
        workflow_id="two", name="two", schema_version=1, graph_json=desk.strategy.model_dump_json()
    )


async def strategy_buys(desk: FailureDesk, quantity: int = 9) -> None:
    await desk.order(KR, BUY, quantity)
    await desk.app.store.execute_autocommit("UPDATE orders SET strategy_id = 'two' WHERE rowid = (SELECT MAX(rowid) FROM orders)")


def always(direction: str) -> Chain:
    return [
        price(KR),
        ("cond", "condition_filter", when("px", left_field="latest_close", threshold="1", emit_direction=direction)),
        ("size", "position_sizer", {"signal_node_id": "cond", "sizing_mode": "fixed_qty", "fixed_quantity": "20"}),
        ("order", "order_intent", {"source_node_id": "size"}),
    ]


async def held(desk: FailureDesk) -> int:
    return int(desk.held(KR))


@pytest.mark.parametrize(("on", "left"), [(True, 5), (False, 0)])
async def test_a_sell_signal_leaves_shares_a_person_bought(desk: FailureDesk, on: bool, left: int) -> None:
    await desk.order(KR, BUY, 5)
    await strategy_buys(desk)
    await use(desk, owned(always("bearish"), on))
    desk.price(KR, opening(KR, MONDAY), "100")
    await desk.run_once(desk.broker.now)
    assert await held(desk) == left
    await desk.run_once(desk.broker.now + timedelta(minutes=2))
    assert await held(desk) == left


async def test_a_stop_protects_a_persons_shares_only_when_the_setting_is_off(desk: FailureDesk) -> None:
    """The strategy never bought. A person holds 14 and the price fell by 10%."""
    await desk.order(KR, BUY, 14)
    desk.price(KR, opening(KR, MONDAY), "90")
    await use(desk, owned(guarded(KR, stop_loss_pct="0.05"), True))
    await desk.run_once(desk.broker.now)
    assert await held(desk) == 14
    await use(desk, owned(guarded(KR, stop_loss_pct="0.05"), False))
    await desk.run_once(desk.broker.now + timedelta(minutes=2))
    assert await held(desk) == 0


async def test_the_stop_measures_from_what_the_strategy_paid(desk: FailureDesk) -> None:
    """A person bought at 100 and the strategy at 80, so the account's average is 94."""
    await desk.order(KR, BUY, 20)
    desk.price(KR, opening(KR, THURSDAY) + timedelta(hours=1), "80")
    await strategy_buys(desk)
    desk.price(KR, opening(KR, MONDAY), "79")
    await use(desk, owned(guarded(KR, stop_loss_pct="0.05", trailing_stop_pct="0.10"), True))
    await desk.run_once(desk.broker.now)
    assert await held(desk) == 29
    desk.price(KR, opening(KR, MONDAY) + timedelta(hours=1), "75")
    await desk.run_once(desk.broker.now)
    assert await held(desk) == 20


async def test_the_strategy_buys_its_own_size_beside_a_persons_shares(desk: FailureDesk) -> None:
    await desk.order(KR, BUY, 30)
    await use(desk, owned(always("bullish"), True))
    desk.price(KR, opening(KR, MONDAY), "100")
    for minutes in (0, 2, 4):
        await desk.run_once(desk.broker.now + timedelta(minutes=minutes))
    assert await held(desk) == 50


@pytest.mark.parametrize(("on", "left"), [(True, 500), (False, 0)])
async def test_a_rebalance_to_zero_leaves_shares_a_person_bought(desk: FailureDesk, on: bool, left: int) -> None:
    await desk.order(KR, BUY, 500)
    await strategy_buys(desk, 60)
    chain: Chain = [("mix", "rebalance_allocator", {
        "target_weights": {KR.canonical: "0"}, "own_shares_only": on, "drift_threshold": "0"})]
    await use(desk, chain)
    desk.price(KR, opening(KR, MONDAY), "100")
    await desk.run_once(desk.broker.now)
    assert await held(desk) == left


async def test_the_stop_works_whatever_others_paid(desk: FailureDesk) -> None:
    """Another program's round trip moved the account's average cost from 100 to 60."""
    await strategy_buys(desk)
    [stock] = [s for s in desk.broker.stocks.values() if s.symbol == KR]
    stock.cost = D(60)
    await use(desk, owned(guarded(KR, stop_loss_pct="0.05"), True))
    desk.price(KR, opening(KR, MONDAY), "50")
    assert (await desk.run_once(desk.broker.now)).intents_emitted == 1
    assert await held(desk) == 0


async def test_a_portfolio_without_order_records_stops_the_node(desk: FailureDesk) -> None:
    class Plain:
        get_account_snapshot = desk.broker.get_account_snapshot

    result = await WorkflowRunner().run(
        graph(owned(always("bearish"), True)), run_id="r", mode=TradingMode.PAPER,
        as_of_utc=desk.broker.now, market=desk.app.scheduler._market_data, portfolio=Plain(),
    )
    assert result.intents == () and result.halted_reason is not None


async def test_a_simulation_does_not_depend_on_the_setting() -> None:
    results = []
    for on in (True, False):
        chain = owned(guarded(Symbol.parse("KRX:005930"), stop_loss_pct="0.02", trailing_stop_pct="0.03"), on)
        chain[2][2].update({"threshold": "1"})
        result = await BacktestEngine().run(graph(chain), bars(walk(300, seed=4)))
        results.append([(f.side, f.quantity, f.fill_price) for f in result.fills])
    assert results[0] == results[1] and len(results[0]) > 6


# --- Which strategies have it -----------------------------------------------


def test_every_builder_writes_the_setting() -> None:
    made = build_workflow(
        [AddNodeOp(node_id=n, node_type=t, config=c) for n, t, c in always("bullish")],
        workflow_id="g", name="g", description="", execution_policy=ExecutionPolicy.DRY_RUN,
    )
    assert made.node_map()["size"].config["own_shares_only"] is True


async def test_a_sentence_makes_a_strategy_that_sells_its_own_shares_and_says_so() -> None:
    result = compile_sentence("삼성전자 RSI 30 이하 매수, 70 이상 매도, 손절 5%")
    assert result.spec is not None and result.spec.own_shares_only
    texts = [a.text_ko for a in result.understanding.assumptions]
    assert "이 전략이 산 주식만 팔아요." in texts
    graph_ = compile_strategy_spec(result.spec.model_copy(update={"own_shares_only": False}))
    back = decompile_workflow_to_spec(graph_)
    assert back is not None and back.own_shares_only is False
