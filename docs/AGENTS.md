# AGENTS.md — The documentation standard

This file defines SignalLoom's document structure, tier taxonomy, writing rules, and mechanical verification gates enforced by `python3 scripts/verify_docs.py`.

## The tier taxonomy: one home per fact

Each fact has one owning tier; every other document links to that home rather than restating the rule or specification.

| Tier | Job | Does NOT belong there |
|---|---|---|
| Root [AGENTS.md](../AGENTS.md) | Standing orders an agent needs in every session (1-3 lines each), linking to owning homes | Worked examples, long rationale, subsystem internals, restated catalogs |
| [docs/AGENTS.md](AGENTS.md) | Documentation structure, tier rules, word budgets, and slop checklist | Coding rules (-> `core-guidelines/`), runtime architecture (-> `architecture.md`) |
| [architecture.md](architecture.md) | Ordered system map: layers, data flow, execution parity, extension seams | Per-subsystem API details (-> `subsystems/`), decision rationale (-> `.agents/notes/`), coding conventions (-> `core-guidelines/`) |
| [core-guidelines/](core-guidelines/README.md) | Numbered language- and domain-agnostic coding rules (`G.*`, `B.*`, `F.*`, `D.*`, `P.*`) in [G.1](core-guidelines/general.md#g1) format | Broker-specific quirks (-> `subsystems/`), review checklists for bug classes (-> `defensive-patterns/`) |
| [defensive-patterns/](defensive-patterns/README.md) | Artifact-scoped review checklists for high-cost bug classes (duplicate orders, token bans, stale UI) | General coding style (-> `core-guidelines/`), architecture rationale (-> `.agents/notes/`) |
| [subsystems/](subsystems/README.md) | One reference page per subsystem: contracts, data types, invariants, operational constraints | Cross-cutting design rationale (-> `.agents/notes/`), step-by-step tutorials (-> `cookbook/`) |
| [cookbook/](cookbook/README.md) | Step-by-step how-to guides with numbered verification steps | Design rationale (-> link the owning Agent Note) |
| [postmortem/](postmortem/README.md) | Incident write-ups: what broke, root cause, why guardrails missed it, and new gates added | Planned architecture proposals (-> `.agents/notes/proposed/`) |
| [Agent Notes](../.agents/notes/README.md) | Decision records (`proposed/`, `implemented/`, `rejected/`, `archived/`): problem, decision, alternatives considered, consequences | Current API reference (-> `subsystems/`), incident war stories (-> `postmortem/`) |
| [verification.md](verification.md) | Deterministic 5-layer verification policy (zero LLM-as-judge, anti-gaming, able-to-fail standards) | Per-layer test commands (-> `testing.md`), coding rules (-> `core-guidelines/`) |
| [e2e-gui-testing.md](e2e-gui-testing.md) | Real Chromium and native macOS GUI runs, safe targets, artifacts, and recovery | General test policy (-> `testing.md`), scenario data (-> [Hydrogen catalog](../scripts/e2e_gui/hydrogen-e2e-spec.json)) |
| [design-system.md](design-system.md) | Frontend semantic tokens, Dark/Light & KR/Global palettes, Astryx/Radix primitive catalog | Feature business rules (-> `subsystems/`), general frontend coding rules (-> `core-guidelines/frontend.md`) |
| [deployment.md](deployment.md) | GHCR multi-arch images, Docker Compose self-hosting, Mac Mini Tailscale CD & rollback | Local dev setup (-> `development.md`), CI workflow rationale (-> `.agents/notes/`) |
| [development.md](development.md) / [testing.md](testing.md) / [glossary.md](glossary.md) | Local dev workflow, test strategy, and canonical domain vocabulary | Subsystem schemas (-> `subsystems/`) |

## Writing rules

- **Current-state prose outside historical tiers.** `architecture.md`, `subsystems/`, `core-guidelines/`, and `implemented/` Agent Notes state what the system requires or ships today. Keep future plans inside `proposed/` Agent Notes or the README roadmap.
- **Concrete terms over metaphors.** Name the exact Pydantic model, protocol, endpoint, error code, or state transition. Reserve `contract` for preconditions, postconditions, and invariants callers rely on.
- **Relative Markdown links.** Reference repository files with relative links so `scripts/verify_docs.py` mechanically checks every target and heading anchor.
- **Keep docs synchronized with code.** Any PR changing a documented type, broker constraint, risk rule, or workflow node updates its owning doc in the same commit.

## Wordcount budgets

`scripts/verify_docs.py` enforces standing-doc wordcount ceilings to keep agent context sharp:

- Root `AGENTS.md`: <= 1,200 words
- `docs/AGENTS.md`: <= 1,000 words
- `docs/architecture.md`: <= 1,800 words
- `docs/verification.md`: <= 1,000 words

When a document approaches its ceiling, relocate detail to its owning tier first, condense redundant wording second, and raise the ceiling only when justified.

## The slop checklist

Audit every documentation PR against this list:

- **Duplicated rules:** Search for distinctive phrases; keep one owning home and link elsewhere.
- **Status drift:** Avoid inline "implemented!" or "coming soon" annotations inside reference docs.
- **Reasoning transcripts:** Keep the final contract and durable rationale; delete step-by-step narration or rejected scratch work.
- **Spec-speak in `implemented/` notes:** Implemented Agent Notes use present tense (`## Decision`, `## Consequences`), never `## Proposal` or `## Acceptance criteria`.
- **Emphasis inflation:** Reserve bold or callouts for invariants whose violation causes financial loss, data corruption, or API bans.
