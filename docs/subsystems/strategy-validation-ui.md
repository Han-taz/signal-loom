# Validation, operation, comparison and race screens

Contract of the 검증 and 운용 tabs, `/strategies/compare` and `/strategies/race`. The numbers themselves are defined in [quant-analysis.md](quant-analysis.md), and the frame around the screens in [desktop-frame.md](desktop-frame.md).

| Screen | Entry point | Reads |
|---|---|---|
| 검증, `?tab=test` | `ValidationTab` | Verdict, validation job, map and walk-forward jobs |
| 운용, `?tab=run` | `OperationsTab` | Schedules, account, market calendar, verdict, counterfactual, receipts |
| 비교 | `CompareScreen` | Verdicts and jobs of up to five strategies, `POST /quant/portfolio` |
| 모의 경주 | `RaceScreen` | `/shadow` |

Both tabs take `StrategyTabProps` from the strategy editor and nothing else.

## 검증

- The order is fixed: verdict and luck, failed checks with a next step, seen against unseen, five numbers, curves, trust tests, tables. A return never comes first.
- The sentence about where the profit came from stands directly under the headline, also when that check passed.
- The page shows three kinds of result, and only one is the verdict:
  - **Verdict** of the saved rule.
  - **Stale:** the rule was edited, saved or not, or an older engine version judged it. The old numbers stay hidden until they are asked for, under the version they belong to. Maps cannot run on them.
  - **What-if:** a test with other assumptions. It has no verdict badge, and the list and 운용 never use it.
- A test of unsaved edits saves first. When the save fails, nothing is tested.
- When limit prices were not touched, a line under the five numbers counts the missed buys and missed sells.
- Assumptions stay at the bottom edge of the tab. The form leaves an untouched field out of the request, because a date written out would cut off later prices.
- Jobs belong to the server. The tab finds them through `recent_jobs`, so progress, failures and results survive leaving the page. A price download keeps its job ID in the browser under `backfill.<strategy ID>` and starts the test when it is done. A rank also needs the prices of its market fund, and the download names that fund as a comparison.
- [`quant-text.ts`](../../frontend/src/lib/quant-text.ts) holds every sentence about a check, reason, refusal or warning. An outcome or check that this version does not know is shown as unknown, never as a pass. `verdict-sentences.test.ts` holds each claim of a sentence against the numbers beside it, for checks that the server's own functions made on both sides of every cut-off (`backend/tests/test_verdict_sentences.py`). A new sentence needs a row in its table.
- `triesText` and `unseenUsage` say how often the strategy was tried and what had been seen. Previews show no return, so they are counted apart from the tries and named in both places.
- A missing value shows its reason. Text and SVG positions may use floats; every printed number comes from decimal text.

## 운용

- Starting saves the rule, asks the server for PAPER again and then stores one schedule. Its ID is derived from the strategy ID, so a repeated press cannot start it twice. Success is shown only when the server returns the same settings.
- Enabling and a test run also ask for PAPER again. Pausing and deleting never do, and work while trading is halted.
- Deleting a schedule deletes only the schedule, whatever its ID looks like.
- A test run respects market hours.
- The permission shown is `effective_execution_policy`.
- **Expected and actual** compares the strategy's own fills with every equally long stretch of its test, from the 5th to the 95th percentile. A yearly rate is not scaled down, since short periods vary far more. Nothing is judged before 20 sessions. The largest fall is compared with the 95th percentile of the reshuffled histories.
- Stop prices repeat the arithmetic of `position_guard` in `workflow/nodes.py`. Without an average cost the price is unknown and that stop does not work. The API does not report the high since the purchase, so a trailing stop shows the price below which it sells for certain. When the last receipt carries `trailing_stop_unknown`, the row says "알 수 없음" and why.

## 모의 경주

- Any saved strategies of one currency can enter, at most five.
- "지금 확인" respects market hours.
- An edited strategy cannot be promoted, and can restart from day 0. Promotion asks for PAPER again and defaults to approval.
