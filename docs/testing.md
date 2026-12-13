# Testing Policy

Testing strategy and test layers for SignalLoom. All verification adheres to the zero-LLM-as-judge proof standards in [docs/verification.md](verification.md) and behavioral testing rule [G.9](core-guidelines/general.md#g9).

## Test layers

| Layer | Scope | External network? | Required in CI |
|---|---|---|---|
| **Harness & Static AST gates** | `scripts/verify_docs.py`, `scripts/verify_invariants.py`, `scripts/test_harness_gates.py` | No | Yes |
| **Unit & Property tests** | Domain types, `Decimal` math, `RiskManager` rules, rate limiter, token cache, DAG topological runner, `Hypothesis` stateful/property invariants | No | Yes |
| **Contract / Replay tests** | Mocked KIS HTTP/WebSocket payloads (`respx`/recorded JSON fixtures) verifying KR/US exchange mapping, `tr_id` selection, error-code retries (`EGW00123`, `EGW00201`), and deterministic backtest outputs | No | Yes |
| **Paper integration tests** | Real KIS Paper server (`openapivts:29443`) smoke tests: token fetch, quote read, balance read, limit order + cancel | Yes (Paper only) | Opt-in (`KIS_PAPER_APP_KEY` set) |
| **Frontend tests** | Component tests for Kill Switch, order confirmation dialogs, and `@xyflow/react` graph serialization round-trips | No | Yes |

## Mandatory test invariants

1. **Prove every rejection path.** Every new `RiskRule`, Pydantic schema constraint, trading-mode guard, or `OrderIntent` validator must include at least one negative test proving an invalid or unsafe input is rejected.
2. **Never hit live broker endpoints in tests.** Tests must assert that `TradingMode.LIVE` is rejected unless explicitly mocked; no automated test suite may ever transmit a live order.
3. **Deterministic financial math.** Backtest and indicator tests use fixed OHLCV fixtures, fixed timestamps (`timezone.utc`), and exact `Decimal` assertions (never `pytest.approx` on money quantities where exact tick/cent rounding is specified).
4. **Idempotency verification.** Execution tests must verify that replaying the same `idempotency_key` does not invoke `BrokerAdapter.submit_order` a second time.
5. **Kill Switch fail-closed test.** Verify that activating the Kill Switch blocks all new `OrderIntent` submissions immediately, even for strategies already mid-run.
