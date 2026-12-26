# Subsystem: Workflow DAG Engine

Reference contract for `backend/app/workflow/`, executing visual and code-defined trading strategies identically across `BACKTEST`, `PAPER`, and `LIVE` modes.

## Graph schema contract

Every persisted strategy is a `WorkflowGraph` JSON object validated by Pydantic v2 (`extra="forbid"` on node configs, [D.2](../core-guidelines/data-exchange.md#d2)):

- `schema_version`: positive integer (initial version `1`).
- `id`, `name`, `execution_policy` (`AUTO` | `APPROVAL_REQUIRED` | `DRY_RUN`).
- `nodes[]`: `{ id, type, config, ui_position }` where `type` must exist in `NODE_REGISTRY` ([B.4](../core-guidelines/backend.md#b4)).
- `edges[]`: `{ id, source, source_handle, target, target_handle }`.

Every load rejects cyclic graphs and edges to missing nodes. Saving and patching also run the input checks below, so an incomplete workflow stored earlier can still be opened, but cannot be saved until it is complete.

## Input ports

Each node class declares `inputs` next to its config model. `port` is the config field that stores the upstream node ID, or a list of IDs when `many` is true. `GET /api/v1/workflows/node-types` serves them as `inputs: [{port, accepts, required, many}]` with `label_ko` and `label_en`.

`validate_workflow_semantics` requires that:

- every required input is connected to a node of an accepted type;
- every config reference has a matching edge, and every edge is used by an input;
- a condition reads an output its source provides (`value` from an indicator, `latest_close` from price data).

A required input whose config field is optional may stay unset when exactly one edge enters the node. A logic gate's `primary_node_id` is a choice among `source_node_ids`, not an input.

`WorkflowValidationError` responses keep `detail` as a list of English strings and add `errors: [{op_index, node_id, field, code, message_ko, message_en}]`. `op_index` is null when no patch operation caused the issue.

## Patch operations

`POST /api/v1/workflows/validate-patch` and the Copilot apply operations through `apply_workflow_patch` ([decision](../../.agents/notes/implemented/architecture/2026-12-24-workflow-editor-agent-tools.md)). A batch returns a valid candidate or raises; it never returns a partial result.

- `add_node`, `update_node_config`, `connect`, and `disconnect` write the reference and its edge together. A condition's `threshold` and `right_node_id` replace each other.
- `remove_node` reconnects consumers of a signal node to its own signal source. Conditions that read a removed indicator are removed too. A logic gate left with one source is replaced by it.
- Removal never changes what a logic gate trades. If the gate loses its main signal, another signal takes over only when it can buy, reads the same price data, and `bearish_policy` is not `primary_only`; a signal connected in the same batch needs the same symbol. A gate with `bearish_policy: none` is not replaced by a source that can sell. Otherwise the batch is rejected with `removal_changes_strategy`. The [editor](strategy-editor.md) refuses the same removals; both run [`gate_removal_cases.json`](../../backend/tests/fixtures/gate_removal_cases.json).
- Removal that leaves a sizer or order node without input is rejected with `removal_breaks_orders`, unless the batch reconnects or removes that node.
- `set_policy` only tightens unless the API caller sets `allow_policy_escalation`. The Copilot never sets it.
- `add_edge`, `remove_edge`, and `rewire_input` remain accepted with the same request shape.

## Strategy sentences

`POST /api/v1/strategy-dna/compile` turns a Korean or English sentence into a `StrategySpec` and a graph. Only rules build it, in four steps:

1. [`sentence_words.py`](../../backend/app/workflow/sentence_words.py) splits the sentence into typed words. A word counts only if it matches to its last letter, so an unknown ending makes the whole word unknown.
2. [`sentence.py`](../../backend/app/workflow/sentence.py) groups conditions with the action they lead to. Each word ends as read, with the settings (`Fact`) it stands for, or as unread. Nothing else can put a setting into the strategy.
3. [`dna_parser.py`](../../backend/app/workflow/dna_parser.py) resolves the stock and builds the graph.
4. [`prompt_reading.py`](../../backend/app/workflow/prompt_reading.py) reads the graph back and compares it with the words. A word whose setting is missing goes to `not_understood`. A setting that no word asked for goes to `assumptions`. `differences` says what was asked and what was built.

[`graph_reading.py`](../../backend/app/workflow/graph_reading.py) reads any graph by its connections, whatever its nodes are called. It states the same `Fact` values, and it finds rules that contradict each other: entry and exit on one condition, or conditions that never hold together.

What the words mean:

- **Joins:** "그리고", "이고", or conditions side by side need all of them. "또는" and "거나" need any. The engine has one join per entry, so "A이고 B이거나 C" is unread as a whole. A market filter ("코스피 200일선 위일 때") combines with either.
- **Holding:** "때만", "동안", and "only while" tie holding to the condition, so the stock is sold when it ends. "보유", "계속 보유", "장기 보유", and "팔지 말고" add no sell rule. "RSI 30 이하일 때만 매수하고 보유" ties nothing, because a dip ends as soon as the price recovers. "200일선 위일 때만 매수하고 보유" sells below the line. A cross is true for one bar only and cannot be held through.
- **Holding time:** the engine has none, so "한 달 보유" is unread.
- **Stop and target:** a percentage belongs to the label next to it, read from left to right. "5% 떨어지면 매도" is a stop from the purchase price, "고점 대비 5% 빠지면 매도" a trailing stop.
- **Crossing or state:** for a purchase, "20일선 뚫고", "돌파", "올라서면", "올라오면" and "넘어서면" mean the day on which the price crosses its average (`crosses_above`). "위면", "위일 때", "높으면" and "넘으면" mean every day above it. A sale or a hold always means the state, so "20일선 이탈 시 매도" also sells when the crossing itself was missed. "20일 신고가 돌파" compares with the high of the days before, which is a crossing by itself.
- **A formula block** counts for the words it does. `crosses_above`, a crossing written as two comparisons, a price against its average, an RSI level and the forms of `formula_rules.py` are recognised, also when `and` joins them. Any other formula is shown as it is.
- A word that changes its neighbour ("아니면", "말고", "절반", "50%") makes that rule unread, so the opposite is never built.
- A value outside the engine's range is unread. It is not moved to the nearest allowed value.
- **Numbers without a name:** in "RSI 30 이하 매수, 70 이상 매도" the second number belongs to the RSI as well, and an assumption says so. If the sentence names no indicator, nothing is built: `suggestions` starts with the same sentence with RSI in it, for the user to confirm. "손절 7" means 7%, and an assumption says so.
- **Price words:** "종가", "주가", and "가격" only introduce a condition on the price. A strategy runs at an interval while the market is open and uses the price at that time, so "종가에 매수" is unread, and "종가가 20일선 위" gets an assumption that says which price is used.
- **Highs and lows of a period:** "20일 고가 돌파" and "10일 저가 이탈" compare with the days before today. "저가 이탈" without a period is unread.
- **Bands:** "볼린저밴드 하단에서 사고 상단에서 팔아" reads the second side as the same band. Without a band in the sentence, "상단" is unread.
- **Volume:** "거래량이 평소 두 배" becomes the formula `volume >= 2 * sma(volume, 20)[1]`. An assumption says that "평소" is the average of the 20 days before. "거래량이 적으면" is unread, because today's volume is still growing.
- **Runs, gaps and the day before:** "3일 연속 떨어지면", "갭 상승 3%", "전일 대비 -3%", "거래대금이 평소의 3배", "거래대금 500억 이상" and "7만원 이하면" become formulas too. [`formula_rules.py`](../../backend/app/workflow/formula_rules.py) owns one form for each and reads it back, and `frontend/src/lib/plain-formula.ts` says it in words. "갭 상승" without a size is 2%, and an assumption says so. "52주" and "1년" are 250 trading days.
- **What can never happen:** "RSI가 200을 넘으면" or a share of 200% is not built. `why_impossible` gives the reason and a sentence that works, and no model is asked about it.
- **What the reader has no words for** comes with a reason, in `understanding.reasons`. The reason says that the app cannot do something only when neither a block nor a formula can. For a low volume or a day before it gives a formula to use, and a test parses each one.
- **"많이 빠지면"** names no number. For a purchase it is read as 10% below the 20-day high, and "조금씩 사모으는" as split buying. Both stand among the assumptions. "많이 빠지면 매도" is unread, because a stop must not be a guess.
- **The traded stock:** an index with a rule of its own ("나스닥100 200일선 위일 때만") is a market filter and never the stock. Nothing is built when the sentence starts with a word that nobody read, or names a second stock. The name of one company wins over the nickname of another.
- An alias that several companies share ("배터리") names no stock.
- **The app's own words** are always read: [`condition_words.py`](../../backend/app/workflow/condition_words.py) describes every condition and reads that description back.

The strategy is named after its stock and buying rule, such as "KODEX 200 200일선 위 보유" ([`strategy_names.py`](../../backend/app/workflow/strategy_names.py)). The chat and the new-strategy screen add a number when a saved strategy has the name.

`understanding` gives character offsets for each phrase. `missing` names the section that kept a strategy from being built. When a part is unread, a model may word the sentence again ([rephrasing](copilot.md#what-a-model-may-do)). Its sentences stand in `suggestions`, with `label_ko` "이렇게 이해했습니다", "뜻이 가까운 문장" or "예시", and nothing is built from them before they are sent. A chat request builds nothing while a part is unread, except an amount of money, which it reports. [`test_strategy_sentences.py`](../../backend/tests/test_strategy_sentences.py) compares the graph with every clause of a generated corpus. Add a new wording to the corpus first.

## Shipped strategies

[`strategy-library.ts`](../../frontend/src/lib/strategy-library.ts) holds the preset library and [`recipes.ts`](../../frontend/src/lib/recipes.ts) the techniques of the four questions. The [new strategy screen](strategy-editor.md) filters the library by category and market and searches names, summaries and tickers. The original presets stay in `workflow-graph.ts`.

- Library presets start as `APPROVAL_REQUIRED` and order at market. Their sizes fit the default risk limits on a 10,000,000 KRW / 10,000 USD account. `max_order_notional` applies to purchases only.
- Each summary states every period, threshold, exit and size in the graph.
- The UI tests strategies on real daily bars only, for 120 days or the longest lookback plus 60, up to 365. The generated bars bundled with presets are test input.

The frontend tests write the shipped graphs and samples to `backend/tests/fixtures/`, and fail when those copies are stale. [`test_shipped_strategies.py`](../../backend/tests/test_shipped_strategies.py) replays them and checks buys, every promised exit and the default limits. After a deliberate change, run `pnpm --dir frontend test -u strategy-library`.

## Strategy list

`/strategies` reads `GET /workflows`, `GET /workflow-edit-times` (the graph carries no timestamp), `GET /schedules` and `GET /quant/verdicts`. A failed read shows as unknown, never as untested or unscheduled. Rows sort by verdict, then last save, never by return.

- **Duplicate** saves with `expected_revision=0`, so it cannot overwrite. Schedules and test results are not copied.
- **Delete** is blocked while a schedule of the strategy is enabled. Paused schedules are named in the confirmation and removed after the graph, because `DELETE /workflows/{id}` removes only the graph.

## Execution semantics

1. `WorkflowRunner` computes a deterministic topological order of `nodes`. Outside a replay, up to four nodes whose inputs are ready run at once. Records and intents keep the topological order. Four is the limit because a paper account allows 0.8 requests a second, and time spent waiting for a turn counts against the node's timeout.
2. Each node receives an immutable `NodeContext` containing `run_id`, `mode`, `as_of_utc`, resolved upstream outputs, read-only market/portfolio accessors, and a node timeout budget.
3. Nodes emit typed `NodeOutput(data, signals, intents, telemetry)` and never invoke `BrokerAdapter.submit_order` directly ([B.1](../core-guidelines/backend.md#b1)).
4. Every node invocation writes a `NodeRunRecord` (inputs hash, outputs, latency, LLM token usage if applicable, errors) to the audit trail.
5. Collected `OrderIntent` values pass to `RiskManager` -> `ExecutionEngine` after graph evaluation (or at an explicit `risk_gate` / `order_intent` terminal node).

## When a read fails

A failed node stops only the nodes that depend on it. The run is marked with `halted_reason`, sends one `schedule_halted` alert after its orders, and **only sells**: no buy of any branch is sent, because a missing input may have forbidden it. A `rebalance_allocator` sends nothing, because its sales fund its purchases.

If the quote works and the daily history does not, `ohlcv_data` passes on the live price without bars. This applies when no bars were read since the last regular open, or when quote and history together take longer than 15 seconds.

| Rule | Without the history |
|---|---|
| Stop-loss, take-profit | Work. They compare the live price with the broker's average cost |
| Price level (`latest_close` against a fixed threshold) | Can sell |
| Trailing stop | Sells only if the average cost alone proves the fall, unless its own later read succeeds |
| Indicator, crossing, `bar_count` | Give no signal, not `else_direction` |
| Logic gate | `any` sells if another source is bearish. `all` waits for every source |
| AI signal | The model is not asked, unless a condition before it gave a signal |

`position_guard` also checks a held position while the rule before it has too few bars, for example after a listing.

If the quote itself fails, nothing of that symbol trades in that run.

## Supported strategy families

- **Quantitative / Indicator:** `ohlcv_data` -> `indicator` (pure-`Decimal` SMA, EMA, RSI, momentum, Bollinger upper/lower/%B, MACD histogram, prior-bar Donchian high/low, rolling drawdown %, SMA disparity %, and ATR %) -> `condition_filter` -> `position_sizer` -> `order_intent`. A signal without an owner's note records what it compared at that run (`sma(120) 73000`). The compiler writes no note, and `note_of_the_owner` ignores the ones older versions wrote, because an edit left their numbers stale.
- **Settled values:** RSI, EMA and MACD depend on every earlier bar, so a short read gives another value than a long one. `workflow/warmup.py` states how many bars make the first one weigh less than 1 in 10,000 (RSI(14): 155). The runner makes each price node read that many for the indicators it feeds. The node's `lookback` still decides what other nodes see. A formula with `rsi` or `ema` gets the same bars. The chat, the radar and the chart read the same number, so all show one value for one day. On a paper account the first run of a long EMA, such as 200 days, may miss its time limit while about 13 pages load. The pages are kept, and the next run continues.
- **AI Research & Hybrid:** `ohlcv_data` -> (`indicator` -> `condition_filter` ->) `ai_signal` (OpenAI/LiteLLM-compatible `LLMClient`, deterministic in `BACKTEST`, fail-closed `neutral` on errors/low confidence, emits `NodeSignal` only per [B.1](../core-guidelines/backend.md#b1)) -> deterministic `position_sizer` -> `order_intent`. Selectable proxy models are discovered dynamically via `GET /api/v1/llm/models` (60s TTL cache, non-chat models filtered, fail-soft fallback) and exposed in both Easy Mode and the Expert `NodeInspector`. Natural-language stock/ETF discovery (`GET /api/v1/market/symbols/search`) combines a curated KR/US catalog with Korean chosung/theme matching and an optional fail-soft AI resolver strictly validated against `Symbol` schemas.
- **DCA / Portfolio Rebalancing:** `rebalance_allocator` (sell-before-buy target-weight drift rebalancing; takes no input and reads its own prices). Institutional SEC 13F-HR holdings tracking (`GET /api/v1/gurus`, `GET /api/v1/gurus/{guru_id}/holdings`) fills the order ticket from 발굴 and builds Top-5 portfolios as `rebalance_allocator` workflows ([13F Guru Tracker Agent Note](../../.agents/notes/implemented/feature/2026-12-18-sec-13f-guru-tracker.md)).
- **Universe ranking:** `universe_rank` holds the best of 3 to 50 symbols ([below](#universe-ranking)).
- **Hybrid & Custom:** Any combination above, optionally extended via future sandboxed `python_code` (`CodeNode`).

## Formula conditions

`formula_condition` reads one `ohlcv_data` node and emits a signal when its [formula](quant-analysis.md#formula-conditions) is true at the newest bar. Missing history or a division by zero emits no signal. Until the session has closed, a formula that reads `volume` counts only if more volume today could not turn its answer: "twice the average" can become true at noon, "below the average" only after the close. Saving rejects a formula that does not parse, with the character position, and one whose warm-up exceeds the source's `lookback` (`lookback_too_short`), because it could never be ready.

## Volatility sizing

`position_sizer` with `sizing_mode: volatility_target` buys `min(max_equity_fraction, target_volatility / realized)` of equity. `realized` is the annualised sample deviation of the last `volatility_lookback` daily returns (20-252, default 60), computed in `Decimal`. With too little history or no price movement it holds. It tops up a holding only when that is more than 10% short of its target, and it never trims.

## Universe ranking

`universe_rank` takes no input and emits its own orders. All symbols share one currency, because KR and US prices are on [different bases](market-history.md#price-basis).

- **Score.** The weighted sum of each factor's percentile, `(rank - 1) / (n - 1)`. Equal factor values share their average rank, and equal scores go in symbol order. `momentum`, `low_volatility`, `drawdown` and `trend_distance` all prefer the higher value. A symbol with too little history is excluded and reported.
- **Selection.** A holding stays while its rank is at most `keep_rank`; free places go to the best others. Unfilled places and `cash_buffer` stay in cash.
- **Timing.** The ranking uses only sessions before the current week, month or quarter. The node trades toward the target during the first `reconcile_sessions` sessions (default 5) and then waits. Buys use the cash that is there now, so a rotation needs one session to sell and later ones to buy. A strategy started after the window waits for the next period.
- **Unreadable data.** If the broker fails for one symbol, returns no bars, or returns none of the last finished session, the node fails. The run then sends none of its orders, and the next interval of the same day tries again.
- **Short history.** Nothing is sold because its history is missing. A holding without a rank keeps its shares and its place (`kept_without_data`). With fewer ranked symbols than `top_n + 1`, or than the whole universe if that is smaller, the node holds everything with `hold_reason: too_few_ranked`.
- **Own shares only.** The node counts and sells [the shares its own orders bought](#whose-shares-are-sold). It leaves a symbol alone and reports it in `left_alone` (`order_open`) when an order of the strategy went out today, waits for approval or is unconfirmed, and with `outside_sale` or `account_changed` while [its shares are in doubt](ownership.md). Only the rest of a sale that ended today may go out again.
- **Stable target.** Every partly finished rotation selects the same target, so nothing is stored between sessions. A holding within 10% of its target size is left alone.
- **Schedules.** A graph with this node runs once per trading date of its exchange, whatever `interval_seconds` says, because a second run could repeat a buy that is still open. "Run now" takes the same daily place and is refused when it is gone or the market is closed; only a `DRY_RUN` may be repeated. A run that was halted, blocked by the full stop or cut off gives its place back, and the symbols it had already ordered are left alone. Closed hours are neither claimed nor recorded as a run. Its node timeout is 120 seconds: the first run of a period may need one page of history per symbol, and other schedules wait meanwhile.

## Whose shares are sold

The account has one position per symbol, and another program or a person may trade it too. `own_shares_only` on `position_sizer` and `rebalance_allocator` ("이 전략이 산 주식만 판다") decides what the strategy counts and sells:

| | On | Off |
|---|---|---|
| Purchases | Up to the size, beside shares bought by others | Up to the size, counting every share |
| Sales | Only shares that this strategy's orders bought | The whole position, whoever bought it |
| Stops of a `position_guard` before the sizer | Measure from the price this strategy paid, and its own purchase day | Measure from the account's average cost. They protect shares bought by hand |

- Absent means on. The upgrade turned it on for every saved strategy that never chose, and tells the user (`own_shares_turned_on`) until a channel took the message or the app showed it. The user can turn it off.
- A strategy that the upgrade changed, with a guard, that owns none of the shares in the account no longer protects them. Its schedule then carries the notice `hand_bought_shares_not_guarded:<symbol>`, with one alert. If a strategy owns only a part of the position, the notice is `partly_guarded:<symbol>`.
- `workflows.graph_json` never contains the setting, because the released version refuses to run a graph with an unknown one. It is in `own_shares_json`, and the store writes it into every graph it returns ([`own_shares.py`](../../backend/app/db/own_shares.py)).
- `universe_rank` always works as if it were on.
- A simulated account belongs to one strategy, so the setting changes nothing in a backtest, and it is not part of a strategy's version hash.

[Share ownership](ownership.md) decides which shares are the strategy's when others trade the stock, and what happens while nobody can say. The [decision record](../../.agents/notes/implemented/feature/2026-12-25-own-shares-only.md) lists the rejected alternatives of the setting.

## Re-entry cooldown

`position_guard.reentry_cooldown_bars = N` (3 when absent) turns a bullish signal neutral until the Nth daily bar after the day of the last exit has closed. Whatever N is, a stop or target that sold blocks purchases of that strategy until its session has closed: at every run of a falling day a stop would otherwise buy and sell again. The exit day itself does not count. A scheduled run and Shadow Arena do not count today's bar before the regular close, so they buy no earlier than a backtest. It applies only while the symbol is not held, and `guard_trigger` reports `cooldown`.

| Run | Exit used |
|---|---|
| Backtest | The fill that closed the position |
| Scheduled | The newest stored SELL order of the symbol in this trading mode, by any strategy or person, dated by its creation day because KIS orders expire with their session. Unconfirmed SELL orders count, rejected and unfilled cancelled ones do not |
| Shadow Arena | The entry's newest virtual sale. Its records keep no reason, so every sale blocks the rest of its session |

A sale made outside SignalLoom has no stored order, so scheduled runs cannot wait after it. A portfolio view without exit history halts the node instead of ignoring the setting.

## Trailing stop peak

`trailing_stop_pct` measures from the highest price since the position was opened. That is the fill price and close of the entry day, then the high of every later session.

- Backtests and Shadow Arena keep the peak in the simulated position.
- A scheduled run computes it from stored orders and the daily history, so a restart loses nothing, a partial sale keeps it, a re-entry starts over and a split rescales it.
- Prices that strategy runs read count from today's regular open to the close, and only after the last read of today's bar. A price from an earlier day can be in the basis from before a split. Live can therefore sell on a price that daily bars never show.
- Before a sale, the guard reads the newest history page again, because a broker can restate prices during the session.

### Which orders prove a position

For a strategy that sells only its own shares, the peak starts at its own oldest purchase, and nothing has to match. For one that sells the whole position, [`position_ledger.py`](../../backend/app/scheduler/position_ledger.py) replays the orders of the current trading mode. Only a confirmed fill opens or changes a position. The replay must explain the account:

- `orders.held_qty_before` is the quantity held when an order was sent. Same-day fills may still be missing from it.
- The share count must match. A different count is a split only if the total cost is unchanged and the count changed by at least 3%.
- The average cost must match within 1%.
- Orders without a stored mode count only if they match without a split.
- The entry day's bar must fit the price paid after the split. Otherwise the history has not been restated yet.

### Unknown peak

If a check fails, only this trailing stop of this symbol stays silent. The guard still sells when the average cost alone proves the fall, and for the stop-loss, the take-profit and a bearish signal. All other nodes and symbols run normally.

| `peak_unknown` | Meaning |
|---|---|
| `no_opening_order` | No confirmed BUY of this mode opened the position |
| `holding_not_explained_by_orders` | Shares were traded outside SignalLoom, or their cost differs |
| `order_unconfirmed` | An order whose fill is unknown may explain the difference |
| `price_history_unavailable` | The history is missing, too slow, or in another price basis |

The reason appears in the node's output, as `trailing_stop_unknown:<symbol>:<reason>` in the run's `messages`, and as `trailing_stop_unknown` in the receipt's `reason_params` and `tags`. The operator gets one `trailing_stop_unknown` alert per position and reason, after the orders of the run. `trailing_stop_alerts` remembers it until a run sees the position closed or proves its peak again. A failed alert is sent again on the next run.

### Limits

- A sale and repurchase outside SignalLoom of the same number of shares, at a cost within 1%, is not visible. The older entry stays, so the stop can fire early.
- Korean bonus shares arrive days after the price moved. Until then the entry day counts with its close only, so the stop can fire late if the entry day's fill was higher. The stop-loss measures from the broker's average cost, which is too high in that time.
- Until the broker has restated either the history or the holding after a split, nothing stored shows that the price basis changed.

The [decision record](../../.agents/notes/implemented/bug-fix/2026-12-25-live-trailing-stop-peak.md) lists the rejected alternatives.

## Backtest replay parity (`backend/app/backtest/`)

- `BacktestBroker` implements `BrokerAdapter` with exact `Decimal` KR/US commission, sell transaction tax, and directional slippage.
- KR sales pay the [statutory rate](../../backend/app/backtest/taxes.py) of the day the fill settles, two sessions after its trade date in Seoul. Korea-listed ETFs are exempt. Only ETFs in the symbol catalog are recognized; any other KR symbol is taxed as a stock. `FeeModel.sell_tax_rate` replaces the table with one flat rate.
- `POST /api/v1/backtests/run` takes either uploaded `bars` or a `bar_range` (`symbols`, `start`, `end`) that the server loads from the [daily history](market-history.md). An unfinished session is left out. `bar_spans` in the result states the dates each symbol really had.
- `BacktestEngine` replays bars chronologically through a point-in-time `HistoricalMarketDataProvider` (`bar.timestamp_utc <= as_of_utc`) and sends every emitted `OrderIntent` through `RiskManager` -> `ExecutionEngine`.
- Default fill timing is `next_open` (signal on bar `t` fills on bar `t+1` open) to prevent look-ahead bias; `same_close` requires explicit opt-in. An order filled or rejected at the next open stops reserving cash and shares before that bar's risk checks.
- `BacktestEngine` runs the graph inside `WorkflowRunner.replaying(graph)`, which validates it once and leaves `inputs_hash` empty. Indicators with a finite window read only the bars that decide their last two values. [`test_backtest_golden.py`](../../backend/tests/test_backtest_golden.py) compares every shipped strategy with results recorded before these shortcuts.
- Identical `(WorkflowGraph, bars, BacktestConfig)` inputs produce identical `fills`, `equity_curve`, and `BacktestMetrics`.

## Scheduled paper/live execution (`backend/app/scheduler/`)

- `StrategyScheduler` is owned by the FastAPI `lifespan` context ([B.3](../core-guidelines/backend.md#b3)) with [one run per strategy at a time](risk-and-execution.md#orders-that-must-fill).
- `market_hours_only=True` checks `is_regular_market_open` in `Asia/Seoul` / `America/New_York` ([B.2](../core-guidelines/backend.md#b2)) before fetching quotes or running the DAG.
- `LiveBrokerMarketDataProvider` overlays the live `BrokerAdapter.get_quote` price on the stored [daily history](market-history.md) once the session of that day has opened (`session_started`). On a closed day or before the open the run sees finished days only. An `ohlcv_data.lookback` that is not stored yet is loaded inside the node timeout (20 seconds). Loaded pages are kept, so a run that times out continues from them next time.
- `ExecutionPolicy` strictly gates dispatch: `DRY_RUN` logs only, `APPROVAL_REQUIRED` alerts via `Notifier` without auto-submitting, and `AUTO` routes every `OrderIntent` through `ExecutionEngine.process_intent` ([B.1](../core-guidelines/backend.md#b1)).
