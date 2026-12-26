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
python3 scripts/verify_ui_text.py
python3 scripts/test_harness_gates.py

# Whitespace & trailing-newline check
git diff --check
```

To run these gates automatically on every commit via [lefthook.yml](../lefthook.yml):

```sh
lefthook install
```

Once `backend/` and `frontend/` workspaces are initialized, add and run:

- Backend: `uv run ruff check .`, `uv run mypy app`, `uv run pytest` (CI adds `-n auto`, which runs the same tests in parallel)
- Frontend: `pnpm lint`, `pnpm typecheck`, `pnpm test`

## Code review and guideline workflow

1. Before writing code, read [core-guidelines/README.md](core-guidelines/README.md) and the matching page in [defensive-patterns/README.md](defensive-patterns/README.md).
2. Cite rules by ID during review (for example, `violates G.6` or `violates B.1`).
3. When adding a new mechanically checkable convention, add its check to `scripts/` in the same PR ([G.2](core-guidelines/general.md#g2)).
4. Update the owning doc in `docs/subsystems/` or `.agents/notes/implemented/` in the same commit as any structural or contract change.

## Branching, PR, and CI/CD workflow

SignalLoom uses a **GitHub Flow into `develop` -> release promotion into `main`** model:

1. **Daily development (`<type>/<slug>` -> `develop`):**
   - Branch off `develop` using the branch naming convention below.
   - Never push directly to `develop`; open a pull request targeting `develop` and merge with **Squash and merge** (the PR title becomes the single commit on `develop`).
   - Required CI checks (`verify-harness`, `verify-backend`, `verify-frontend`) must pass before merging.
2. **Production promotion (`develop` -> `main`):**
   - Never push directly to `main` and never open feature PRs directly against `main`.
   - Open a pull request from `develop` to `main` with title `release: <summary>` (or `release(<version>): <summary>`) and merge with **Create a merge commit** to keep `develop` and `main` histories aligned.
   - GitHub branch protection enforces `require-develop-source` (`.github/workflows/branch-policy.yml`) plus all CI checks (`ci.yml`) before merging.
3. **CD & Releases (`.github/workflows/cd-release.yml`):**
   - Every merge into `main` re-runs the deterministic verification gates (`verify-release-candidate`).
   - Pushing a SemVer tag (`vX.Y.Z`) on `main` or triggering `CD & Release` via `workflow_dispatch` with `release_tag` creates a GitHub Release automatically after all gates pass.

## Branch naming convention

Long-lived branches are `main` and `develop` only. Every working branch created from `develop` must match:

```text
<type>/[<issue>-]<short-kebab-slug>
```

- **Regex (enforced by `scripts/verify_git_conventions.py`):** `^(feat|fix|docs|refactor|test|perf|ci|chore)/([0-9]+-)?[a-z0-9]+(-[a-z0-9]+)*$`
- **Rules:** lowercase ASCII letters, digits, and single hyphens only; max 60 characters; no uppercase, underscores, or spaces; never use `feature/` (use `feat/`).
- **Examples:** `feat/kis-oauth-cache`, `fix/42-us-exchange-code`, `docs/kis-rate-limit`, `chore/git-conventions`.

## Allowed types and recommended scopes

| Type | Branch? | Commit / PR? | Meaning |
|---|---|---|---|
| `feat` | Yes | Yes | New user-facing or trading capability (broker adapter, workflow node, UI view) |
| `fix` | Yes | Yes | Bug fix, safety/risk defect fix, or broker error handling fix |
| `docs` | Yes | Yes | Documentation, core guidelines, defensive patterns, Agent Notes, postmortems |
| `refactor` | Yes | Yes | Internal code restructuring with no observable behavior change |
| `test` | Yes | Yes | Adding or updating unit, contract, property, or E2E tests and fixtures |
| `perf` | Yes | Yes | Measurable performance or latency improvement |
| `ci` | Yes | Yes | GitHub Actions workflows, branch policies, release automation |
| `chore` | Yes | Yes | Tooling, dependencies, harness scripts, editor/repo configuration |
| `release` | No | Yes | `develop -> main` promotion PRs and release tagging |
| `revert` | No | Yes | Reverting a previous commit (`revert: ...`) |

**Recommended optional `<scope>` names:** `kis`, `broker`, `risk`, `exec`, `workflow`, `backtest`, `ai`, `api`, `ui`, `studio`, `notify`, `db`, `harness`, `ci`, `docs`, `release`.

## Commit message and PR title convention

All commits and PR titles follow **Conventional Commits 1.0.0**, enforced mechanically by `scripts/verify_git_conventions.py` (locally via `lefthook.yml` `commit-msg` hook and in CI on every PR):

```text
<type>[(<scope>)][!]: <imperative subject>

[optional body explaining why, trade-offs, and verification evidence]

[optional footer: Refs #123 / BREAKING CHANGE: ...]
```

- **Header format:** `<type>` from the table above, optional lowercase kebab-case `(<scope>)`, optional `!` for breaking changes, `: `, then an imperative subject starting with a lowercase ASCII letter or digit.
- **Length & punctuation:** Header <= 72 characters; **no trailing period** (`.`).
- **Examples:**
  - `feat(kis): add persistent OAuth token cache with async lock`
  - `fix(risk): block order submission when kill switch toggles mid-run`
  - `test(exec): prove duplicate idempotency_key skips broker call`
  - `docs(harness): define branch naming and commit message gates`
  - `release: promote phase 1 KIS paper MVP to main`
- **Exemptions:** Git-generated merge commits (`Merge pull request #...`, `Merge branch '...'`).

## Code marker conventions

- Marker semantics:
  - `FIXME:` — known defect, unsafe edge case, or incorrect behavior that must be fixed before live use.
  - `TODO:` — planned improvement or missing feature with concrete scope.
  - `XXX:` — non-obvious or fragile workaround tied to an external broker quirk (include a link or TR/error code).
- Never use `git push --force` on shared branches; prefer `--force-with-lease` on personal feature branches.
