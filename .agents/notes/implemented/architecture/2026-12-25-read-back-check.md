# Agent Note: The graph decides what is done

Status: implemented

## Problem

The chat showed the model's own report. A model that dropped a filter, or set a stop of 50% for "3%", was shown as complete. The owner's model (`solar-pro4`) also failed on a plain sentence: `create_workflow` was rejected for an invented field, the next `edit_workflow` had no draft to edit, and the turn ended with a question.

## Decision

- **Rules first.** A new strategy or an edit that the rules read completely is built by the rules. No model is asked, not even for the intent.
- **The model extends a draft.** For a partly read sentence, the model receives the rules' graph and the list of missing parts. If it fails, asks a question, or ends with more mistakes than the draft, the draft is offered and the missing parts are listed.
- **The graph is read back.** `workflow/graph_reading.py` walks back from the order node and states the graph as the same `Fact` values a sentence is read into. Node names do not matter. `copilot/read_back.py` compares both sides and gives each clause `done`, `differs`, or `not_checked`. Changes that no clause explains are `not_asked`.
- **One correction.** The model gets one list of what differs, with what was asked and what the workflow has.

## Alternatives considered

- **Compare operations with the message.** Rejected: an operation can be right and have no effect, for example a stop that a new gate bypasses. A real model did this.
- **A second model as judge.** Rejected by the verification policy, and the first model is as sure of a wrong graph as of a right one.
- **Refuse a proposal that differs.** Rejected: the user gets nothing although most of the strategy is right. A named difference lets them decide.
- **Ask the model first and use rules as the fallback.** Rejected after a comparison with the real model: 13 s and no strategy, against 0.1 s and an exact one.

## Consequences

A wish that the rules cannot read is shown as not checked even when the model met it. The exact set of readable sentences now decides how often the model is needed, so new wordings belong in the sentence reader. A strategy with several orders or a rebalancer cannot be read back and is not checked.

For edits, [cards from the graph](2026-12-26-cards-from-the-graph.md) replaces the last two parts of the decision: an unasked change is no longer offered as `not_asked`.
