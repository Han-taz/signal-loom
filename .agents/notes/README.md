# Agent Notes

An **Agent Note** records an architectural, process, or feature decision affecting SignalLoom — specifically **the problem, the chosen decision, what alternatives were rejected and why, and the consequences**.

## Layout and naming

Every Agent Note lives at `.agents/notes/{lifecycle}/{class}/yyyy-mm-dd-topic-title.md`:

- **Lifecycle folders:**
  - `proposed/` — proposals reviewed before implementation.
  - `implemented/` — shipped or adopted decisions, written in **present tense** and kept current with actual paths and contracts.
  - `rejected/` — declined proposals kept only while their rationale prevents re-litigating a tempting mistake.
  - `archived/` — historical implemented notes kept for archival record (`archived/{class}/yyyy-mm-dd-topic-title.md`).
- **Allowed classes:** `feature`, `bug-fix`, `simplification`, `architecture`, `process`, `testing`.

## File format (enforced by `scripts/verify_docs.py`)

The first three lines of every active Agent Note must be:

```markdown
# Agent Note: <title>

Status: <status>
```

where `<status>` matches its lifecycle folder:

- `Status: proposed`
- `Status: implemented`
- `Status: rejected — <one-line reason>`

### Required sections by lifecycle

- **`proposed/`:** `## Problem`, `## Proposal`, `## Alternatives considered`, `## Acceptance criteria`, `## Risks`
- **`implemented/`:** `## Problem`, `## Decision`, `## Alternatives considered`, `## Consequences` (never `## Proposal`, `## Plan`, `## Migration plan`, or `## Acceptance criteria`)
- **`rejected/`:** `## Problem`, `## Proposal`, `## Alternatives considered`

Every Agent Note **must** include `## Alternatives considered` explaining what was rejected and why, so future agents and contributors do not re-litigate settled decisions.
