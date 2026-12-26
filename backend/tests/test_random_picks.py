"""The luck test of a rank: it follows the engine, finds skill, and is fair without any."""

from __future__ import annotations

import math
import random
from decimal import Decimal
from typing import Any

import pytest

from app.backtest.engine import BacktestEngine
from app.backtest.models import BacktestConfig
from app.domain.models import Currency, Exchange, Symbol
from app.engine.market_hours import exchange_trading_date, session_close_utc
from app.quant.models import RandomPicksResult, Reason, Sample, Verdict
from app.quant.random_picks import random_picks
from app.workflow.models import OHLCVBar, WorkflowGraph
from app.workflow.universe_rank import UniverseRankConfig
from tests.quant_samples import weekdays

D = Decimal
FUND = Symbol(exchange=Exchange.KRX, ticker="069500")
COUNT = 900
DAYS = weekdays(COUNT)
Prices = dict[Symbol, list[OHLCVBar]]


def names(count: int) -> list[Symbol]:
    return [Symbol(exchange=Exchange.KRX, ticker=f"{i:06d}") for i in range(1, count + 1)]


def series(symbol: Symbol, drift: list[float], seed: int, deviation: float = 0.012) -> list[OHLCVBar]:
    rng, close, found = random.Random(seed), 20_000.0, []
    for day, daily in zip(DAYS[: len(drift)], drift, strict=True):
        opened = close
        close *= math.exp(daily - deviation**2 / 2 + rng.gauss(0, deviation))
        low, high = sorted((opened, close))
        found.append(
            OHLCVBar(
                symbol=symbol, timestamp_utc=session_close_utc(symbol.exchange, day), volume=1000,
                open=D(round(opened)), high=D(round(high)), low=D(round(low)), close=D(round(close)),
            )
        )
    return found


def flat_universe(size: int, seed: int, count: int = COUNT) -> Prices:
    """No member is better than another, and the past says nothing."""
    flat = [0.0] * count
    found = {s: series(s, flat, seed * 100 + i) for i, s in enumerate(names(size))}
    return {**found, FUND: series(FUND, flat, seed * 100 + 99)}


def rank(count: int, **changes: Any) -> UniverseRankConfig:
    return UniverseRankConfig.model_validate(
        {
            "symbols": [s.model_dump(mode="json") for s in names(count)],
            "factors": [{"kind": "momentum", "lookback": 60, "weight": "1"}],
            "top_n": 2, "keep_rank": 3, **changes,
        }
    )


FEES = BacktestConfig().kr_fees


def judged(
    config: UniverseRankConfig, prices: Prices, *, count: int = COUNT, seed: int = 0, trades: int = 100, **changes: Any
) -> RandomPicksResult:
    """The strategy's account is taken to have made what the node makes in fractional shares."""
    if "strategy_return" not in changes:
        alone = judged(config, prices, count=count, **{**changes, "strategy_return": D(0), "draws": 1})
        modelled = alone.modelled_return.value
        assert modelled is not None
        changes["strategy_return"] = modelled
    first = config.bars_needed
    days = DAYS[first:count]
    trading = FEES.commission_rate + FEES.slippage_rate
    at = session_close_utc(Exchange.KRX, DAYS[-1])
    return random_picks(
        config, prices, days,
        **{
            "market": FUND, "fill_timing": "next_open", "buy_cost": trading,
            "sell_costs": {s: trading + FEES.sell_tax_for(s, at) for s in config.symbols},
            "max_drawdown": BacktestConfig().risk_config.max_drawdown_pct,
            "evidence": Sample(closed_trades=trades, first_day=days[0], last_day=days[-1]), "seed": seed,
            **changes,
        },
    )


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"cadence": "weekly", "weighting": "inverse_volatility"},
        {"cadence": "quarterly", "keep_rank": 2, "top_n": 1},
        {"require_positive_momentum": True, "top_n": 3, "keep_rank": 5},
        {"factors": [{"kind": "low_volatility", "lookback": 120, "weight": "1"}]},
    ],
)
async def test_the_model_earns_what_the_engine_earned(changes: dict[str, Any]) -> None:
    """The random paths come from the model, so it must be a model of the engine."""
    config, prices = rank(8, **changes), flat_universe(8, seed=3)
    engine, judgement = await engine_and_model(config, prices)
    value = judgement.modelled_return.value
    # Buys wait for the cash of the sells, which the model settles at once.
    assert value is not None and math.log1p(value) == pytest.approx(engine, abs=0.05)


async def engine_and_model(config: UniverseRankConfig, prices: Prices) -> tuple[float, RandomPicksResult]:
    """The log return of an account that ran the rank, and the luck test of that account."""
    graph = WorkflowGraph.model_validate(
        {"id": "g", "name": "g", "nodes": [{"id": "r", "type": "universe_rank", "config": config.model_dump(mode="json")}]}
    )
    start = DAYS[config.bars_needed]
    cash = D(50_000_000)
    result = await BacktestEngine().run(
        graph, {s: prices[s] for s in config.symbols},
        BacktestConfig(initial_cash_krw=cash, evaluation_start_utc=session_close_utc(Exchange.KRX, start)),
    )
    assert exchange_trading_date(Exchange.KRX, result.fills[0].filled_at_utc) > start
    final = result.equity_curve[-1].equity_krw
    judgement = judged(config, prices, strategy_return=final / cash - 1)
    shown = judgement.strategy_return.value
    assert shown is not None and math.log1p(shown) == pytest.approx(math.log(final / cash), abs=1e-5)
    return math.log(final / cash), judgement


async def test_a_path_stops_buying_where_the_account_had_to() -> None:
    """All prices fall by three quarters and then recover. The account has stopped by then.

    A model that went on buying called a stopped account skilled: 54% of ranks without skill passed
    in a falling market.
    """
    config = rank(8)
    crash = [0.0] * 150 + [-0.006] * 230 + [0.006] * (COUNT - 380)
    prices = {s: series(s, crash, i) for i, s in enumerate((*config.symbols, FUND))}
    engine, judgement = await engine_and_model(config, prices)
    value, median = judgement.modelled_return.value, judgement.random_median.value
    assert value is not None and median is not None
    assert engine < math.log(0.6)
    assert math.log1p(value) == pytest.approx(engine, abs=0.1)
    assert median < 0, "random paths stop as well, so none of them rides the recovery"


def test_what_the_account_lost_beside_the_model_moves_every_path_alike() -> None:
    config, prices = rank(8), flat_universe(8, seed=5)
    exact = judged(config, prices)
    behind = judged(config, prices, strategy_return=(1 + (exact.modelled_return.value or D(0))) * D("0.9") - 1)
    assert behind.p_value == exact.p_value and behind.modelled_return == exact.modelled_return
    for name in ("strategy_return", "random_low", "random_median", "random_high"):
        before, after = getattr(exact, name).value, getattr(behind, name).value
        assert float((1 + after) / (1 + before)) == pytest.approx(0.9, abs=1e-4)
    assert [b.count for b in behind.distribution if b.low >= behind.strategy_return.value] and sum(
        b.count for b in behind.distribution
    ) == behind.draws


def test_a_rank_that_finds_the_winners_passes_and_its_opposite_fails() -> None:
    """Each symbol rises for a year in turn, which momentum catches and its random twins do not."""
    config = rank(8, top_n=1, keep_rank=1)
    prices: Prices = {FUND: series(FUND, [0.0005] * COUNT, 99)}
    for i, symbol in enumerate(config.symbols):
        drift = [0.004 if (day // 220) % 8 == i else 0.0 for day in range(COUNT)]
        prices[symbol] = series(symbol, drift, i)
    good = judged(config, prices)
    assert good.verdict is Verdict.PASS and good.p_value.value is not None and good.p_value.value <= D("0.05")
    assert good.random_median.value is not None and good.strategy_return.value is not None
    assert good.strategy_return.value > good.random_median.value
    falling = {s: series(s, [-0.004 if (d // 220) % 8 == i else 0.0 for d in range(COUNT)], i) for i, s in enumerate(config.symbols)}
    bad = judged(rank(8, top_n=1, keep_rank=1, factors=[{"kind": "low_volatility", "lookback": 20, "weight": "1"}]), {**falling, FUND: prices[FUND]})
    assert bad.verdict is not Verdict.PASS


def test_it_passes_a_rank_without_skill_about_as_often_as_it_says() -> None:
    """200 random universes. A fair test exceeds three standard errors once in 700 runs."""
    p_values: list[float] = []
    for number in range(200):
        rng = random.Random(number)
        kind = rng.choice(["momentum", "low_volatility", "drawdown", "trend_distance"])
        config = rank(
            8, factors=[{"kind": kind, "lookback": rng.choice([20, 60]), "weight": "1"}],
            cadence=rng.choice(["weekly", "monthly"]), keep_rank=rng.randint(2, 4),
        )
        prices = flat_universe(8, seed=number + 1000, count=400)
        found = judged(config, prices, count=400, draws=199).p_value.value
        assert found is not None
        p_values.append(float(found))
    for level in (0.05, 0.20):
        error = math.sqrt(level * (1 - level) / len(p_values))
        assert sum(p <= level for p in p_values) / len(p_values) <= level + 3 * error


def test_the_same_seed_gives_the_same_answer_and_small_universes_are_exact() -> None:
    config, prices = rank(8), flat_universe(8, seed=5)
    assert judged(config, prices) == judged(config, prices)
    assert judged(config, prices, seed=1).random_low != judged(config, prices).random_low
    small = judged(rank(5), flat_universe(5, seed=5))
    assert small.exhaustive and small.draws == 120
    assert small == judged(rank(5), flat_universe(5, seed=5), seed=0)


def test_a_rank_with_nothing_to_choose_is_not_graded() -> None:
    prices = flat_universe(4, seed=2)
    everything = judged(rank(4, top_n=4, keep_rank=4), prices)
    assert everything.reasons == (Reason.DEGENERATE_BASELINE,)
    # One place among four: four possible portfolios cannot show less than a 25% chance.
    few = judged(rank(4, top_n=1, keep_rank=4), prices)
    assert (few.verdict, few.reasons) == (Verdict.NOT_ENOUGH_DATA, (Reason.TOO_FEW_PLACEMENTS,))
    thin = judged(rank(8), flat_universe(8, seed=5), trades=3)
    assert thin.verdict is Verdict.NOT_ENOUGH_DATA and Reason.TOO_FEW_TRADES in thin.reasons


def test_a_universe_of_winners_is_never_passed() -> None:
    """Every member beat the market. Whatever the rank adds, choosing them took hindsight."""
    config = rank(8, top_n=1, keep_rank=1)
    prices: Prices = {FUND: series(FUND, [-0.0005] * COUNT, 99)}
    for i, symbol in enumerate(config.symbols):
        prices[symbol] = series(symbol, [0.005 if (d // 220) % 8 == i else 0.001 for d in range(COUNT)], i)
    found = judged(config, prices)
    assert (found.members, found.members_ahead, found.hindsight) == (8, 8, True)
    assert (found.verdict, found.reasons) == (Verdict.FAIL, (Reason.HINDSIGHT_UNIVERSE,))
    assert found.p_value.value is not None and found.p_value.value <= D("0.05")


def test_costs_are_charged_to_the_strategy_and_to_random_picks_alike() -> None:
    config, prices = rank(8, cadence="weekly"), flat_universe(8, seed=4)
    free = judged(config, prices, buy_cost=D(0), sell_costs=dict.fromkeys(config.symbols, D(0)))
    costly = judged(config, prices, buy_cost=D("0.01"), sell_costs=dict.fromkeys(config.symbols, D("0.01")))
    for name in ("strategy_return", "random_median"):
        assert getattr(costly, name).value < getattr(free, name).value


def test_the_market_fund_matches_the_currency() -> None:
    from app.quant.planning import MARKET_FUND

    assert {currency: fund.exchange.currency for currency, fund in MARKET_FUND.items()} == {
        currency: currency for currency in Currency
    }
