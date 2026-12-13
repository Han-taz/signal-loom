# Agent Note: Develop-to-main branching and CI/CD protection policy

Status: implemented

## Problem

Direct pushes to `main` or `develop` bypass automated static checks, AST invariants, and test suites. Without a mechanical branch promotion rule, unverified experimental changes can land directly on `main` and break the stable release baseline for an open-source trading platform.

## Decision

1. **Two protected long-lived branches (`develop` and `main`):**
   - Daily work follows GitHub Flow into `develop`: create a short-lived branch `<type>/[<issue>-]<short-kebab-slug>` (`feat`, `fix`, `docs`, `refactor`, `test`, `perf`, `ci`, `chore`) from `develop` and squash-merge back via PR after CI passes.
   - `main` accepts PRs **only from `develop`**, mechanically enforced by `.github/workflows/branch-policy.yml` (`require-develop-source`) combined with GitHub branch protection (`enforce_admins: true`, no force pushes, no branch deletion).
   - Branch names, Conventional Commit messages, and PR titles are mechanically validated by `scripts/verify_git_conventions.py` locally (`lefthook.yml`) and in CI (`.github/workflows/ci.yml`).
2. **Automated CI/CD workflows:**
   - `.github/workflows/ci.yml` runs `verify-harness`, `verify-backend`, and `verify-frontend` on all PRs and pushes to `develop` and `main`.
   - `.github/workflows/cd-release.yml` re-verifies every `main` merge and automates GitHub Release creation on SemVer tags (`v*.*.*`) or manual `workflow_dispatch`.
3. **Solo-maintainer ergonomics:** Branch protection sets `required_approving_review_count: 0` with `enforce_admins: true` and required status checks so the repository owner cannot accidentally push directly to `main` or `develop` but can self-merge PRs once deterministic CI checks turn green.

## Alternatives considered

- **Single `main` branch (pure GitHub Flow):** Rejected because the project needs an integration branch (`develop`) where multi-PR feature work (such as KIS adapter + workflow engine + studio UI) stabilizes before promoting to `main`.
- **Requiring 1 approving review on `main`/`develop`:** Rejected for single-maintainer operation because GitHub forbids approving one's own PR, which would force disabling `enforce_admins` and weaken direct-push protection.
- **Relying on developer discipline instead of `branch-policy.yml`:** Rejected per [G.2](../../../../docs/core-guidelines/general.md#g2); branch-source restrictions must be enforced mechanically in CI so feature PRs targeting `main` fail immediately.

## Consequences

- **Bought:** Neither humans nor agents can push directly to `main` or `develop`; every merge runs deterministic static and test checks; `main` strictly tracks verified `develop` promotions.
- **Cost:** Even small documentation or hotfix edits require a branch + PR cycle (at least two PRs to reach `main`: `branch -> develop -> main`), adding ~30-60 seconds of CI wait per merge.
