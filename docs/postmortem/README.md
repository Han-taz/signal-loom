# Post-mortems

Incident write-ups for SignalLoom: when a bug reaches paper/live execution, corrupts backtest results, or bypasses a guardrail, record **why our process let it through** and what automated gate now prevents recurrence.

A post-mortem is NOT an [Agent Note](../../.agents/notes/README.md). Agent Notes record deliberate design choices; post-mortems record failures and resulting guardrails.

## When to write one

Write a post-mortem when a bug is:

- **Financial or safety critical** (duplicate order, wrong side/qty, missed Kill Switch, paper/live mix-up), or
- **Subtle and systemic** (escaped existing tests/linters and would be costly to rediscover).

## Required format

Save as `docs/postmortem/NNNN-short-slug.md` and register it in the table below:

1. **Executive summary** (one short paragraph: what broke, root cause, why it escaped, durable lesson)
2. **Impact & timeline** (UTC timestamps)
3. **Root cause**
4. **Why guardrails missed it**
5. **Guardrails added** (links to tests, `defensive-patterns/`, `core-guidelines/`, or `scripts/` gates)

| # | Title |
|---|---|
| — | *(No incidents recorded yet.)* |
