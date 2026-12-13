# Glossary

Canonical domain terms used across SignalLoom code, schemas, UI, and documentation. Use these exact names instead of introducing synonyms.

| Term | Definition |
|---|---|
| **Market / Exchange** | Standardized venue enum (`KRX`, `NXT`, `NASDAQ`, `NYSE`, `AMEX`). Vendor-specific codes (such as KIS `NASD` vs `NAS`) exist only inside broker adapters ([G.4](core-guidelines/general.md#g4)). |
| **Symbol** | Canonical instrument identifier pairing `exchange` and `ticker` (e.g., `KRX:005930`, `NASDAQ:AAPL`). |
| **TradingMode** | Execution environment enum: `BACKTEST`, `PAPER`, or `LIVE`. Determines broker endpoint, credentials, rate limits, and safety locks. |
| **WorkflowGraph** | Versioned JSON DAG of typed nodes and directed edges describing a trading strategy (shared between `@xyflow/react` studio and backend `WorkflowRunner`). |
| **WorkflowRun** | One execution instance of a `WorkflowGraph`, recording trigger context, per-node inputs/outputs, AI rationale, and resulting intents. |
| **Signal** | Non-binding analytical output from a quant or AI node (direction, target weight, confidence, rationale). A `Signal` does not place orders on its own. |
| **OrderIntent** | Structured request emitted by a strategy workflow expressing desired side, symbol, quantity/notional, order type, and limit price, prior to risk validation. |
| **RiskGate / RiskManager** | Deterministic rule engine that evaluates every `OrderIntent` against account limits, loss caps, whitelists, market hours, and Kill Switch state before approving or rejecting. |
| **ApprovedOrder** | Type-level proof that an `OrderIntent` passed `RiskManager` and was assigned a persisted `idempotency_key` ready for `ExecutionEngine`. |
| **ExecutionEngine** | Stateful coordinator that submits `ApprovedOrder` records to a `BrokerAdapter`, tracks order lifecycle states, and reconciles partial or full fills. |
| **BrokerAdapter** | Protocol abstracting broker connectivity (`get_quote`, `get_ohlcv`, `get_balance`, `get_positions`, `submit_order`, `cancel_order`, `stream_events`). |
| **Kill Switch** | Global emergency latch persisted in storage that immediately blocks all new order submissions across all workflows and optionally cancels open orders. |
| **Audit Trail** | Immutable DB record linking a `WorkflowRun`, input snapshot, AI prompt/response, `RiskManager` verdict, and broker order/fill IDs. |
