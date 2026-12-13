# Development Guide

Local workflow, environment conventions, and change discipline for SignalLoom.

## Prerequisites

- **Python:** 3.12+ managed with `uv`
- **Node.js:** 22+ managed with `pnpm`
- **Broker credentials (optional for unit/mock tests):** Korea Investment & Securities (KIS Developers) **Paper Trading** `APP_KEY`, `APP_SECRET`, and paper account number stored in local `.env` (never committed).

## Environment isolation

- Default mode is always `TRADING_MODE=paper`.
- Live credentials live in separate environment variables (`KIS_LIVE_*`) from paper credentials (`KIS_PAPER_*`) so a misconfigured flag cannot silently route paper tests to a live account.
- Enable live execution only by setting both `TRADING_MODE=live` and `LIVE_TRADING_ENABLED=true`.

## Verification commands

Run every applicable check before opening a PR or pushing to `main`:

```sh
# Documentation & static harness gates (always required)
python3 scripts/verify_docs.py
python3 scripts/verify_invariants.py
python3 scripts/test_harness_gates.py

# Whitespace & trailing-newline check
git diff --check
```

To run these gates automatically on every commit via [lefthook.yml](../lefthook.yml):

```sh
lefthook install
```

Once `backend/` and `frontend/` workspaces are initialized, add and run:

- Backend: `uv run ruff check .`, `uv run mypy app`, `uv run pytest`
- Frontend: `pnpm lint`, `pnpm typecheck`, `pnpm test`

## Code review and guideline workflow

1. Before writing code, read [core-guidelines/README.md](core-guidelines/README.md) and the matching page in [defensive-patterns/README.md](defensive-patterns/README.md).
2. Cite rules by ID during review (for example, `violates G.6` or `violates B.1`).
3. When adding a new mechanically checkable convention, add its check to `scripts/` in the same PR ([G.2](core-guidelines/general.md#g2)).
4. Update the owning doc in `docs/subsystems/` or `.agents/notes/implemented/` in the same commit as any structural or contract change.

## Commit and marker conventions

- Use Conventional Commits (`feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`).
- Marker semantics:
  - `FIXME:` — known defect, unsafe edge case, or incorrect behavior that must be fixed before live use.
  - `TODO:` — planned improvement or missing feature with concrete scope.
  - `XXX:` — non-obvious or fragile workaround tied to an external broker quirk (include a link or TR/error code).
- Never use `git push --force` on shared branches; prefer `--force-with-lease` on personal feature branches.
