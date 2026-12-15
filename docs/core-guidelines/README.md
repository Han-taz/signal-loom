# SignalLoom Core Guidelines

## Summary

Numbered coding conventions for writing SignalLoom code, modeled after the [C++ Core Guidelines](https://isocpp.github.io/CppCoreGuidelines/CppCoreGuidelines) and `deepseek-harness` Core Guidelines. Every rule carries a stable ID (`G.1`, `B.1`, `F.1`, `D.1`, `P.1`) and follows the structure defined in [G.1](general.md#g1).

## Sections

- [G: General](general.md)
  - [G.1: Write every rule in the standard format](general.md#g1)
  - [G.2: Add a gate with every new rule that a script can check](general.md#g2)
  - [G.3: Store only state, and compute derived values with a function or method](general.md#g3)
  - [G.4: Translate external broker and market data into domain types at the adapter boundary](general.md#g4)
  - [G.5: Make invalid states unrepresentable](general.md#g5)
  - [G.6: Use Decimal for money, prices, quantities, and weights](general.md#g6)
  - [G.7: Do not implement broker-specific or strategy-specific branches inside core infrastructure](general.md#g7)
  - [G.8: Prove correctness with deterministic static checks and executable tests, never LLM or agent self-attestation](general.md#g8)
  - [G.9: Test observable behavior and rejection paths, not internal implementation details](general.md#g9)
- [B: Backend](backend.md)
  - [B.1: Route every order through RiskManager and ExecutionEngine, never directly to a BrokerAdapter](backend.md#b1)
  - [B.2: Use timezone-aware UTC and IANA exchange timestamps, never naive datetimes](backend.md#b2)
  - [B.3: Drive broker and workflow work with structured async lifecycles, not detached polling loops](backend.md#b3)
  - [B.4: Register workflow nodes and broker adapters through registries instead of central dispatch branches](backend.md#b4)
- [F: Frontend](frontend.md)
  - [F.1: Use CSS and browser mechanisms for layout and animation instead of real-time JS calibration](frontend.md#f1)
  - [F.2: Derive order, position, and Kill Switch status from backend truth, never optimistic execution](frontend.md#f2)
  - [F.3: Build feature UI from Design System tokens and Astryx/Radix primitives, never raw palette utilities or hex literals](frontend.md#f3)
- [D: Data exchange](data-exchange.md)
  - [D.1: Validate every external wire payload at the boundary with Pydantic v2 or Zod](data-exchange.md#d1)
  - [D.2: Version persisted workflow graphs and order records explicitly](data-exchange.md#d2)
- [P: Prompt](prompt.md)
  - [P.1: Require AI agents to emit structured analytical schemas, never executable order payloads](prompt.md#p1)
  - [P.2: Describe each agent tool in its tool schema description, not in a duplicated system prompt section](prompt.md#p2)

## Scope

A rule belongs in `core-guidelines/` when it governs **how code is written** regardless of which specific broker, strategy, or feature is being implemented.

- Broker-specific quirks and subsystem API specs belong in [docs/subsystems/](../subsystems/README.md).
- Artifact-scoped review checks for recurring bug classes belong in [docs/defensive-patterns/](../defensive-patterns/README.md).
- Architectural decisions and rejected alternatives belong in [.agents/notes/](../../.agents/notes/README.md).

## How to use these guidelines

1. Before writing code, read [General](general.md) and the section matching the area you are modifying.
2. Before completing a change, review added and modified lines against every applicable rule and fix violations (or document an explicit justification).
3. Cite rules by ID in reviews and commit notes, for example `violates G.6` or `enforces B.1`.
