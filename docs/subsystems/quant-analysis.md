# Subsystem: Quant Analysis

Reference contract for `backend/app/quant/` (statistics, trust tests, jobs and the strategy verdict) and `backend/app/workflow/formula.py` (formula conditions). `models.py`, `cutoffs.py`, the five computation files and `formula.py` are pure: no I/O, no clock, no broker. Nothing here can place an order.

## Number boundary

- Inputs and outputs are `Decimal`. `returns.py`, `stats.py`, `trust.py`, `random_picks.py` and `portfolio.py` compute in `float`; `to_stat()` is the only exit and rounds to six significant digits.
- Quant models use strict `Decimal` fields, so a `float` raises instead of being converted.
- An undefined statistic is `value: null` with a `missing_reason`. NaN, infinity and a stand-in zero never appear.
- Order code cannot import `app.quant` ([G.6](../core-guidelines/general.md#g6)). The formula evaluator is `Decimal` throughout.

## Inputs

- One currency and one market per curve. Days must be strictly increasing; `on_sessions()` filters a merged KR and US curve, which would otherwise understate volatility.
- Exclude warm-up before calling. Annualise with `SESSIONS_PER_YEAR` from `engine/market_hours.py`: 245 for KRW, 252 for USD.
- `risk_free_annual` is divided evenly over the periods.
- Estimates need 60 returns. Total return, drawdown and exposure are facts about the record and have no minimum.
- A closed trade runs from flat to flat in one symbol. Partial exits belong to the same trade.

## Trust tests

Each test returns its own verdict. A record that fails the sample check gives `not_enough_data`, and `TrustTest` refuses to construct a `pass` without that evidence. A baseline in which every path is equal also gives `not_enough_data`. The cut-offs are product policy, not statistical results; [`cutoffs.py`](../../backend/app/quant/cutoffs.py) is their only home and the [verdict table](#verdict) lists them.

- **Random entry** covers a strategy that traded one symbol. It takes the account's own fills, splits them where a session ends without a position, and moves the positions to random dates. Each one keeps its length, the share of cash or shares of every fill, and its cost rates. Every arrangement without overlap is equally likely. An order that was not filled is in no path. The strategy's own arrangement gives exactly the return of its account, so `strategy_return` equals `cost_stress.returns[0]`.
  - A fill at the open keeps its distance to the open of the day. A limit order that filled later keeps its distance to the close, because its discount came with a falling price.
  - A position without an exit is marked at the close of its last day, wherever it is placed.
- Random entry and the bootstrap return a `distribution` of about 40 bins. One bin edge lies exactly on the strategy's return, or on zero for the bootstrap, so the bars beyond it add up to p, or to the losing share.
- **Random picks** covers a strategy whose only order source is one `universe_rank`. A random path keeps the strategy's universe, dates, `top_n`, `keep_rank`, cadence, weighting, cash filter and costs, and swaps the symbols' names once for the whole path. So it holds names for as long as the real ranking does; fresh picks every period would make any steady ranking look exceptional. The strategy and the random paths share one floating-point model of the node, which follows the engine without whole shares and settlement days, and buys nothing once equity is below the drawdown limit of the backtest. p comes from that model. `strategy_return` is the account's, and the gap between it and `modelled_return` is applied to every path, so all returns shown are on the scale of the account. 500 to 2,000 paths, or all of them for up to six symbols.
- **Hindsight.** The same test counts how many members of the universe returned more than the market fund (`KRX:069500` or `AMEX:SPY`) over their common days. When a fair coin would put that many ahead with a chance of 5% or less, the check fails with `hindsight_universe`. Five of five is the smallest such case. A less obvious choice stays invisible, so the `survivorship` warning is always shown.
- **Concentration** adds up what every trade earned after costs, with open positions at the last close. It gives the share of the best trade in the net profit, the return without it, how many of the best trades made the whole profit, and the return without the best five days. All of it is money on the account as it was, not compounded again. The days are not graded: a buyer who never sells depends on a few of them as well. A weak or failed result is a fact, so it is given for a short record too, and only a pass needs enough trades.
- **Block bootstrap** shows how the order and choice of past days changes the outcome. It says nothing about days unlike the record, and nothing about how few trades made the profit.
- **Walk-forward** passes when the test Sharpe is positive and at least half the training Sharpe. It is reported on its own and is not part of the verdict. It needs one full-history curve per parameter cell, then one engine run per fold for the chosen cell. A final test period shorter than the others is dropped.
- **Parameter plane** compares the chosen cell with its eight neighbours, or with the four nearest values when one parameter varies.
- **Cost stress** grades the strategy's own return with commission and slippage scaled; taxes stay as they are. The multiple at which the benchmark would win is reported beside it. It interpolates between tested multiples and never extrapolates.
- **Deflated Sharpe** follows equation 2 of Bailey and López de Prado, [The Deflated Sharpe Ratio](https://www.davidhbailey.com/dhbpapers/deflated-sharpe.pdf) (2014), with per-period Sharpe values and raw kurtosis. The tests reproduce the paper's worked example. With fewer than ten trials only the probabilistic Sharpe is shown, and more than one trial caps the verdict at `weak`.

## Verdict

`results.decide()` turns nine checks into one answer for one strategy revision. It is advice: nothing blocks a paper schedule.

| Check | `pass` | `weak` | `fail` | `not_applicable` |
|---|---|---|---|---|
| `sample` | 100+ closed trades and 5+ years | 30+ and 2+ years, or 10+ and 8+ years | less | never |
| `luck` (random entry or random picks p) | <= 0.05 | <= 0.20 | above, or a universe chosen with hindsight | fixed weights |
| `concentration` (best trade's share of the net profit) | <= 50% | above 50% | no profit without the best trade, or none at all | fixed weights |
| `holding` (against the same market at the same exposure) | in both periods a higher CAGR, a Sharpe ratio at least 1.2 times and a maximum drawdown at most 1.25 times the held one | in each period a higher CAGR, or a Sharpe ratio at least 1.2 times, or a maximum drawdown at most 0.8 times | a period with none of these | never |
| `unseen` | both Sharpe ratios above 0, and the unseen at least half the seen one | above 0 | 0, below, or no trading | never |
| `costs` | positive return at 2x costs | at 1x only | negative | never |
| `reshuffle` (losing share) | <= 20% | <= 40% | above | never |
| `sensitivity` (neighbour median / own) | >= 0.7 | >= 0.4 | below | nothing to vary |
| `attempts` (deflated Sharpe) | >= 0.95 | >= 0.80 | below | under 10 attempts |

- A strategy whose only order source is `rebalance_allocator` is a `holding_plan`, whatever its checks say. It times and picks nothing, so nothing can show that it is more than its market. `summary.holding_plan` states what it cost and risked: rebalances, costs paid and their yearly share of equity, volatility, deepest and longest drawdown, and the worst 12 months.
- `paper_ready` needs `luck` and `concentration` to pass. Being better than luck is the question of the whole verdict, and one lucky trade can answer it, so `weak` in either gives `review` even when nothing else is wrong.
- Following a trend normally means many small losses and a few large gains, so such a strategy is concentrated by nature. The check stays the same. Its sentence says this only when the blocks of the tested rule buy strength, sell on weakness or a stop, and have no profit target (`followsTrend()` in [`rule-traits.ts`](../../frontend/src/lib/rule-traits.ts)). Names and categories play no part ([decision](../../.agents/notes/implemented/architecture/2026-12-25-verdict-claims.md)).
- Timing several symbols at once, or a rank next to other orders, has no test yet: `luck` is `not_enough_data` with `luck_untested`, and the outcome is `not_enough_evidence`.
- Otherwise a failed `sample` gives `not_enough_evidence`. After that any `fail`, more than two `weak`, or `weak` luck or concentration gives `review`. A test that could not be graded also gives `not_enough_evidence`. Everything else is `paper_ready`.
- `headline.probability_above_zero` asks whether the return per risk of these days could be noise around zero. A rising market alone makes it high, and `luck` asks about the rule. The screen leaves it out, because 95% beside a failed `luck` reads as a contradiction.
- `sensitivity` runs on request and is `not_run` until then, which never blocks.
- A closed trade runs from flat to flat. A `rebalance_allocator` portfolio never goes flat, so each sale that rebalances it counts instead, and `trade_unit` says so.
- The last 30% of the sessions are the unseen period. `unseen_period` is `used` when any earlier run showed part of it: another version, a what-if, a map, a walk-forward, a backtest over stored prices, or a preview of another version. `earlier_versions` counts the other versions whose return was shown, and `previewed_versions` those whose signals only were. `attempts` counts returns, so its numbers carry `previewed` beside `attempts`.
- `holding` compares the strategy after costs with `matched_exposure`. Each period gets its own grade and the worse one counts: an advantage that exists only in the seen 70% is what a fitted rule looks like. Earning more alone is weak, because more risk does that too. All margins are one fifth. The two Sharpe values have a standard error near 0.3 over ten years, so a smaller gain says nothing.
- A fixed-weight portfolio is compared with its own target mix, bought once and left to drift, at the portfolio's average invested share. The check then asks whether rebalancing added anything.
- Only the default period, capital, costs, fill timing, risk-free rate and seed can give the verdict. Any other validation is a **what-if**: its job carries `what_if: true`, keeps its full result, and never replaces a verdict. An explicit start or end is a what-if even when it is today. Submitting the default again puts its finished job back as the verdict.
- The verdict is stored per revision and becomes `stale` when a node or connection changes, or when `ENGINE_VERSION` does. Renaming or moving a node changes nothing. Editing back to a tested version restores its verdict.

### Attempts

`quant_trials` keeps one row for each version of a strategy ID and each set of assumptions, from validations, what-ifs, parameter maps, walk-forwards and `POST /backtests/run` over stored prices. The deflated Sharpe is computed when a verdict is read, so attempts made later weaken an earlier verdict. Validations, what-ifs and backtests always count. Cells of a map count only if they were known before this version was first validated: checking the neighbours of a finished rule is not a search for a better one. A preview shows no return and does not count.

The spread of the attempts is the larger of two: over all different results, and over one result per rule. Otherwise repeating one rule with many seeds would lower the bar it has to clear. Copying a strategy to a new ID starts a new count.

### Benchmarks

`buy_and_hold` buys the traded symbols once, at the strategy's first possible fill and with its buying costs, fully invested: one symbol, a rebalance's target proportions, or a universe split equally. `matched_exposure` holds that mix at the strategy's average invested share, reset daily without costs. The headline excess uses `buy_and_hold`.

### Calibration

Measured on 25 December 2026 over the 45 library strategies with the default costs and 10,000,000 KRW or 10,000 USD, with the cut-offs fixed before the run. Running each parameter map as well changed no verdict.

| Verdict | Strategies |
|---|---|
| `review` | 26 |
| `holding_plan` | 10 |
| `not_enough_evidence` | 8 |
| `paper_ready` | 1 |

| Check | pass | weak | fail | not applicable | not enough data |
|---|---|---|---|---|---|
| `sample` | 4 | 29 | 12 | 0 | 0 |
| `luck` | 1 | 5 | 21 | 10 | 8 |
| `concentration` | 10 | 13 | 11 | 10 | 1 |
| `holding` | 0 | 5 | 28 | 0 | 12 |
| `unseen` | 16 | 7 | 10 | 0 | 12 |
| `costs` | 28 | 0 | 5 | 0 | 12 |
| `reshuffle` | 19 | 9 | 5 | 0 | 12 |
| `sensitivity` | 22 | 3 | 7 | 0 | 13 |
| `attempts` | 0 | 0 | 0 | 45 | 0 |

- The run before the concentration check and the exact random entry had three `paper_ready`. `krx-rsi-oversold` and `krx-hyundai-aligned-averages` are now in `review`, because their p rose from 0.031 to 0.102 and from 0.047 to 0.083. Hyundai also made 60% of its profit in one trade. The engine changed between the runs as well (sales at the market, settled indicators), so not every difference comes from the tests.
- The one left, `krx-kb-bollinger-to-middle`, passes `luck` at p = 0.046 and is `weak` in `sample` and `holding`. One of 27 timed strategies with p below 0.05 is what luck alone would give.
- `concentration` is `weak` or `fail` in 17 of the 26 strategies in `review`. No strategy is stopped by it alone.
- No strategy passes `holding`. Of the 33 with enough trades, 28 would have done better, at no clearly higher risk, by holding. Six of the fixed-weight portfolios are among them, which their own outcome shows as a fact.
- All ten holding plans are the fixed-weight portfolios.
- The library has no universe rank, so this distribution says nothing about ranks.

Prices were daily bars from a public chart service for 26 December 2016 to 24 December 2026, put on the [KIS basis](market-history.md#price-basis): US adjusted for splits and dividends, KR for splits. Against the KIS bars stored on the same day (125 to 365 days, 15 symbols), US closes agree within 0.01%, KR stocks differ by more than 0.1% on one to five days each (at most 1.6%), and KR ETFs differ on most days (at most 1.6%). Eight symbols are younger than ten years. The library was written by people who know these ten years, so the share that passes is flattered. [`calibrate_verdicts.py`](../../backend/scripts/calibrate_verdicts.py) repeats the measurement on any directory of bars.

### False passes

How often a strategy without any skill is `paper_ready`. Measured on 25 December 2026 with [`measure_false_passes.py`](../../backend/scripts/measure_false_passes.py): 300 random rules per row through the production engine and tests, on ten years of random prices whose members share a market factor and have equal expected returns. A third of the timed rules buy with limit orders, which are missed when the price rises. The last column shows the rate if neither `luck` nor `holding` counted.

| Kind | Market (a year) | `luck` p <= 5% | 95% interval | `paper_ready` | 95% interval | Without the two baselines |
|---|---|---|---|---|---|---|
| Rank of 8 to 12 | 0% | 2.3% | 1.1 to 4.7% | 0.3% | 0.1 to 1.9% | 6.7% |
| | +8% | 3.3% | 1.8 to 6.0% | 2.0% | 0.9 to 4.3% | 31.7% |
| | -8% | 5.7% | 3.6 to 8.9% | 0.0% | 0.0 to 1.3% | 0.0% |
| One symbol, timed | 0% | 3.7% | 2.1 to 6.4% | 0.7% | 0.2 to 2.4% | 2.3% |
| | +8% | 5.7% | 3.6 to 8.9% | 1.7% | 0.7 to 3.8% | 8.3% |
| | -8% | 3.0% | 1.6 to 5.6% | 0.3% | 0.1 to 1.9% | 1.7% |

- **What the cut-off implies.** A rule without skill may pass `luck` in 5% of cases, and `paper_ready` requires that pass. Over the three markets it passed in 3.8% of ranks (2.7 to 5.2%) and 4.1% of timed rules (3.0 to 5.6%). The two rows at 5.7% are within the error of 300 tries. Every rate of `paper_ready` is below 5%, and so is every upper end of its interval.
- **The account of a rank and its model.** Half of the ranks end within 3% to 5% of their model, and 95% within 13% to 23%. Before the model stopped at the drawdown limit, comparing the account with it passed 12% of these ranks at 0% a year and 54% at -8%.
- **Limit orders.** Timed rules with limit purchases reached p <= 5% in 5.5% of 308 cases, and the others in 3.4% of 592. The difference is within the error.
- **Weak luck.** Ending in `paper_ready` with `weak` luck would raise the rates to between 0% and 6.0%.
- **What `holding` and `concentration` add.** Little here: without `holding` the rates are 0% to 2.7%, and without `concentration` 0% to 2.0%. In a rising market most checks pass by themselves, and `luck` carries the verdict. `concentration` is there for the owner's decision and not for this rate: chance can spread a profit over many trades.
- **Fixed weights** are never `paper_ready`, by rule. A run of 300 per market, before `holding` existed, had 2% to 55% of them pass every check except `luck`.
- **Universes of winners.** In the same earlier run, a rank over the best 8 of 60 symbols, picked after the fact, was never ready in 180 tries, against 25% to 78% with `luck` ignored. In 900 ordinary universes the hindsight rule fired twice.
- These rates are for one attempt. Trying ten rules and keeping the best multiplies them, which `attempts` answers only from ten attempts on.

`test_false_passes.py` runs 16 ranks in a steep market and allows 4 passes: at the 5% ceiling, more happen once in 1,100 sets of strategies. `test_random_picks.py` holds the test alone to its stated 5% and 20% within three standard errors over 200 universes.

## Jobs

`QuantJobService` runs one job at a time on spawned processes, at most four and at least two fewer than the cores ([decision](../../.agents/notes/implemented/architecture/2026-12-25-quant-jobs-and-verdicts.md)).

- A job reads stored bars only. It never fetches, and [backfills](market-history.md#backfill-jobs) run beside it. Missing history gives 409 `history_not_loaded`; a validation with a rank also needs the market fund.
- Workers end with their job, and also when the server is killed. The largest universe, 50 symbols over ten years, takes about 400 MB per worker, and a validation uses three.
- The job ID is the hash of the graph, assumptions, bar identity and task. The same request returns the same job; one that failed, was cancelled or was interrupted runs again. Raise `ENGINE_VERSION` in `planning.py` when a code change alters results.
- Validations run before queued maps and walk-forwards. A cancel stops the processes at once. A restart marks unfinished jobs `interrupted`.
- Limits: 400 engine runs, 50 symbols, 15 values per axis, 50 walk-forward combinations, 5 symbols for a preview.
- The newest 200 finished jobs are kept, and those behind each strategy's newest verdict.
- Evaluation starts when every symbol has its warm-up. A rank starts when it has one more ranked symbol than places. All cells of a map start on the same day.

## HTTP

All paths start with `/api/v1/quant`. Decimals are strings in both directions. Malformed bodies give 422 with FastAPI's `detail` list; a well-formed request that cannot run gives 422 with `code`, `message` and `detail`.

| Endpoint | Behavior |
|---|---|
| `POST /jobs` | `{task: {kind, workflow_id or workflow, settings, ...}}`; 202 and the job. Kinds: `validation`, `parameter_plane`, `walk_forward` |
| `GET /jobs/{job_id}` | Progress, then `result` |
| `POST /jobs/{job_id}/cancel` | Idempotent |
| `GET /verdicts`, `GET /verdicts/{workflow_id}` | All saved strategies, or one with its checks; `?revision=` for an older one. `recent_jobs` names the newest job of each kind for the saved version, so that a screen finds its jobs again |
| `POST /preview` | Signals, trades and match counts of a saved or unsaved graph, the last two years by default. Loads up to 12 missing pages |
| `POST /parameters` | Settings that can be varied, with suggested values |
| `POST /portfolio` | Correlation, risk shares and combined curve of symbols and validation jobs |
| `POST /formula/check` | 200 with canonical text and warm-up, or an error with its position |
| `POST /rank/preview` | Ranking of a `universe_rank` config from stored bars |

Refusal codes: `no_orders`, `mixed_currencies`, `too_many_symbols`, `too_many_runs`, `too_many_values`, `start_too_early`, `history_too_short`, `nothing_to_tune`, `unknown_parameter`, `invalid_parameter_value`, `strategy_error`, `invalid_as_of`, `invalid_range`, `duplicate_member`, `weights_too_large`, `job_has_no_curve`, `no_common_days`.

## Formula conditions

`parse_formula(text)` returns the canonical text and the required `warm_up`, or raises `FormulaError` with a code and character position. The grammar is in the module docstring.

- `x[n]` looks back `n` bars and accepts only a non-negative literal, so a formula cannot name a future bar.
- `highest` and `lowest` include the current bar. Write `highest(high, 20)[1]` for a breakout level; the `donchian_high` indicator excludes the current bar by itself.
- `change(x, n)` is a difference, `stdev` is the population form, and `atr(n)` is a simple average in price units.
- `volume` of an open session is judged as described under [formula conditions](workflow-engine.md#formula-conditions) of the engine.
- A missing value or a division by zero makes the whole condition not ready, including inside `or`.
- `ema` and `rsi` carry every earlier bar. The price node reads as many as the `indicator` node needs for the same period ([settled values](workflow-engine.md#supported-strategy-families)), and `sma`, `ema` and `rsi` round to eight decimals like it. So both give one value on the same bars, in a preview, a backtest and a scheduled run.
