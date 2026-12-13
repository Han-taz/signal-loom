# Defensive Patterns

Review checklists for high-cost bug classes in SignalLoom. While [Core Guidelines](../core-guidelines/README.md) govern how to write clean code in general, Defensive Patterns record the concrete failure modes reviewers must hunt for before merging changes to sensitive trading artifacts.

## Five habits

- **Fail closed on capital risk.** Any ambiguity (stale token, unknown order status, missing risk config, parse error) blocks order submission rather than proceeding with defaults.
- **Keep one source of truth.** Broker fills, persisted order state, and canonical domain models own truth; caches and UI components derive from them.
- **Isolate vendor quirks at the boundary.** KIS TR IDs, exchange code splits, rate limits, and token lifetimes never leak past `KISAdapter`.
- **Keep changes minimal and verifiable.** Every risk or execution change includes a targeted rejection test and deterministic replay fixture.
- **Preserve auditability.** Every automated decision must be reconstructible from persisted inputs, rationale, and broker responses.

## Artifact routing table

| Changing | Read before coding / reviewing |
|---|---|
| Broker adapters, KIS auth/rate limit, order submission, fill sync, RiskManager | [broker-and-execution.md](broker-and-execution.md) |
| Workflow DAG runner, `CodeNode`, AI nodes, FastAPI endpoints, WebSockets | [api-and-workflow.md](api-and-workflow.md) |
| Next.js dashboard, Kill Switch UI, React Flow studio, order tables | [frontend.md](frontend.md) |
| Concurrency, timezones, persistence migrations, refactors, secrets | [general.md](general.md) |
