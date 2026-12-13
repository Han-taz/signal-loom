# Cookbook

Step-by-step extension guides with concrete verification steps.

## Adding a new Core Guideline rule

1. Choose the owning section in [docs/core-guidelines/](../core-guidelines/README.md) (`G`, `B`, `F`, `D`, or `P`) and assign the next unused integer ID.
2. Write the rule in exact [G.1](../core-guidelines/general.md#g1) format (`<a id="...">`, `## <ID>: <Imperative title>`, `### Reason`, at least one Example, `### Enforcement`).
3. Add the rule link to [docs/core-guidelines/README.md](../core-guidelines/README.md).
4. If the rule is mechanically checkable, add its check to `scripts/` or linter config in the same PR ([G.2](../core-guidelines/general.md#g2)).
5. Run `python3 scripts/verify_docs.py`.

## Adding a new Workflow Node (Phase 2+)

1. Define the node's strict Pydantic `Config` (`extra="forbid"`) and register the node via `@register_node("<category>.<name>")` ([B.4](../core-guidelines/backend.md#b4)).
2. Ensure the node never submits broker orders directly ([B.1](../core-guidelines/backend.md#b1)) and uses `Decimal` for financial fields ([G.6](../core-guidelines/general.md#g6)).
3. Add unit tests covering valid execution and invalid config rejection.
4. Register the matching node metadata/UI card in `frontend/` and add a graph serialization round-trip test.
5. Document the node in [docs/subsystems/workflow-engine.md](../subsystems/workflow-engine.md).

## Adding a new Broker Adapter (Phase 4+)

1. Create `backend/app/brokers/<broker>/` implementing `BrokerAdapter`.
2. Keep all vendor-specific fields, exchange codes, and error codes private inside the adapter ([G.4](../core-guidelines/general.md#g4)).
3. Implement per-mode credential isolation, token caching, and internal rate limiting ([broker defensive patterns](../defensive-patterns/broker-and-execution.md)).
4. Add recorded-fixture contract tests covering auth expiry, rate limiting, and order rejection paths.
5. Add a subsystem page `docs/subsystems/broker-<broker>.md` and link it from [docs/subsystems/README.md](../subsystems/README.md).
