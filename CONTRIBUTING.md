# Contributing to SignalLoom

Thank you for contributing to SignalLoom. Before opening a pull request, read these three documents in order:

1. [AGENTS.md](AGENTS.md) — Repository standing orders and non-negotiable trading safety invariants.
2. [docs/core-guidelines/README.md](docs/core-guidelines/README.md) — Numbered coding conventions (`G.*`, `B.*`, `F.*`, `D.*`, `P.*`).
3. [docs/defensive-patterns/README.md](docs/defensive-patterns/README.md) — Review checklists for broker execution, risk guards, workflow engines, and UI state.

## Documentation and decision records

- Follow [docs/AGENTS.md](docs/AGENTS.md) for documentation tiers and placement ("one home per fact").
- For architectural or protocol changes, open or update an Agent Note in [.agents/notes/](.agents/notes/README.md).
- Run `python3 scripts/verify_docs.py` before committing any documentation or guideline changes.

## Safety disclaimer for pull requests

Never commit real broker API keys, account numbers, `.env` files, or live trading logs. All broker integration tests in CI must target mocks or explicitly opt-in paper-trading environments.
