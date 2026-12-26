# AGENTS.md

SignalLoom is an open-source stock auto-trading platform unifying visual node workflows, quantitative backtesting, multi-agent AI research, and portfolio rebalancing behind a deterministic risk and execution engine. Read [docs/architecture.md](docs/architecture.md) before changing `backend/` or `frontend/`; follow [docs/AGENTS.md](docs/AGENTS.md) for documentation.

## Coding standards

**Read and follow [SignalLoom Core Guidelines](docs/core-guidelines/README.md) when writing code.**

Read [docs/defensive-patterns/README.md](docs/defensive-patterns/README.md) before changing broker adapters, order execution, risk guards, workflow DAG execution, FastAPI endpoints, or frontend trading controls.

## Trading safety invariants (non-negotiable)

- **Paper-first default.** Every broker adapter defaults to `TradingMode.PAPER`. Live trading requires explicit opt-in (`LIVE_TRADING_ENABLED=true`) and separate live credentials; never reuse paper keys, URLs, or `tr_id` values against live endpoints ([KIS subsystem](docs/subsystems/broker-kis.md)).
- **No direct broker orders from strategies or AI.** Workflow nodes, AI agents, and custom `CodeNode` scripts emit `OrderIntent` values only. Every order must pass `RiskManager` -> `ExecutionEngine` -> `BrokerAdapter` ([B.1](docs/core-guidelines/backend.md#b1)).
- **Exact decimal arithmetic.** Represent money, prices, quantities, fees, taxes, and weights with `Decimal` on the backend and string-encoded decimals over JSON; never use binary `float` for financial calculations ([G.6](docs/core-guidelines/general.md#g6)).
- **Idempotent order submission.** Every execution request carries a deterministic `idempotency_key` persisted before calling the broker so retries and duplicate triggers cannot submit duplicate orders ([broker defensive patterns](docs/defensive-patterns/broker-and-execution.md)).

## Deterministic verification (no LLM-as-judge)

- **Static and test proofs only.** Never rely on LLM or agent self-review, prose assurances, or proxies ("it compiles") to certify correctness. Every claim must be backed by static analysis, type checks, AST gates, and executable tests ([docs/verification.md](docs/verification.md), [G.8](docs/core-guidelines/general.md#g8)).
- **Encode recurring rules in code.** When a check can be verified mechanically, enforce it in `scripts/` or linter config rather than relying on prose instructions ([G.2](docs/core-guidelines/general.md#g2)).
- **No gate weakening.** Never silence or weaken tests, risk assertions, or linter/type checks (no bare `# type: ignore` or `# noqa`) to make a run pass; prove every new gate fails on a broken case.

## Repository layout

```text
AGENTS.md          Standing orders for agents (CLAUDE.md symlinks here)
docs/              Human- and agent-facing technical docs (docs/AGENTS.md)
  architecture.md        Ordered system map and data flow
  verification.md        Deterministic 5-layer verification policy (zero LLM-as-judge)
  development.md         Local setup, git workflow, TODO/FIXME semantics
  testing.md             Testing policy, replay determinism, risk-rejection proofs
  glossary.md            Canonical domain vocabulary
  core-guidelines/       Numbered design rules (G.*, B.*, F.*, D.*, P.*)
  defensive-patterns/    Artifact-scoped review checklists for high-cost bug classes
  subsystems/            Per-subsystem contracts and invariants
  cookbook/              Step-by-step extension guides
  postmortem/            Incident write-ups and motivated guardrails
.agents/notes/     Active decision records (proposed / implemented / rejected / archived)
scripts/           Mechanical verification gates (verify_docs.py, verify_invariants.py, ...)
backend/           Python 3.12+ FastAPI trading core, workflow engine, broker adapters
frontend/          Next.js App Router dashboard and React Flow strategy studio
```

## Commands

```sh
python3 scripts/verify_docs.py             # Doc harness gate: links, G.1 format, Agent Notes, budgets
python3 scripts/verify_invariants.py       # Static AST gate: B.1, B.2, G.6, no bare suppressions
python3 scripts/verify_ui_text.py          # Raw-code gate: every backend code has a Korean sentence
python3 scripts/verify_git_conventions.py  # Branch name & Conventional Commit message gate
python3 scripts/test_harness_gates.py      # Able-to-fail self-tests proving gates reject violations
uv --directory backend run ruff check .    # Backend lint (including DTZ timezone rules)
uv --directory backend run mypy --strict app  # Backend strict static type check
uv --directory backend run pytest          # Backend unit, contract, property, and API tests
pnpm --dir frontend lint                   # Frontend ESLint check
pnpm --dir frontend typecheck              # Frontend strict TypeScript check
pnpm --dir frontend test                   # Frontend behavioral Vitest suite
pnpm --dir frontend build                  # Frontend production Next.js build
```

Keep [docs/development.md](docs/development.md) as the setup home.

## Workflow and change discipline

- **Branching & commit discipline.** Never push directly to `main` or `develop`. Branch from `develop` as `<type>/<short-kebab-slug>` (`feat`, `fix`, `docs`, `refactor`, `test`, `perf`, `ci`, `chore`), squash-merge via PR to `develop`, promote `develop` -> `main` via merge PR, and use Conventional Commits (`<type>[(<scope>)]: <subject>`) enforced by `scripts/verify_git_conventions.py` ([docs/development.md](docs/development.md)).
- **Record non-trivial decisions.** Before introducing a new architectural boundary, persistence schema, or broker/risk contract, write an Agent Note under [.agents/notes/](.agents/notes/README.md) with explicit `## Alternatives considered`.
- **Update docs with code.** Every change that alters a subsystem contract, node schema, broker quirk, or guideline updates its owning doc and passes `python3 scripts/verify_docs.py` in the same commit.
- **Prove rejection paths.** Every new or modified risk rule, input validator, or trading-mode guard must include a test proving an invalid or unsafe case is rejected ([docs/testing.md](docs/testing.md)).
- **TODO markers:** Use `FIXME` (broken or unsafe), `TODO` (planned follow-up), or `XXX` (fragile workaround) with a concrete reason ([docs/development.md](docs/development.md)).
- **Trailing newlines:** Every text file ends with exactly one trailing newline; check with `git diff --check`.

## Type safety and documentation prose

Backend Python uses full type annotations checked under strict mypy/pyright and Pydantic v2 validation at every wire boundary. Frontend TypeScript compiles under `strict: true` with no implicit `any`.

Write direct, concrete prose. State contracts, failure modes, ownership, and timing rather than narrating control flow or review history. Keep one home per fact and link elsewhere ([docs/AGENTS.md](docs/AGENTS.md)).

## Editing these instructions

`CLAUDE.md` symlinks to `AGENTS.md`; always edit `AGENTS.md`. Keep every standing order concise (one to three lines) and link to its owning doc instead of duplicating details here.
