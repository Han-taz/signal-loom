# Agent Note: Separable change sets

Status: implemented

## Problem

A sentence with several changes produced one proposal that the user could only take or leave as a whole. A change that the model forgot was not visible.

## Decision

`backend/app/copilot/change_set.py` keeps the base graph and one group of operations per request. The server finds dependencies by replaying the changes without each earlier one. Applying a selection replays it from the base. The set accepts the base graph and every graph it returned.

The server also splits the user's message and compares its parts with the model's report, so a forgotten part is shown.

## Alternatives considered

- **Apply each group to the canvas as it is.** Rejected: two changes that reconnect the same sizer give a different graph in the other order, and one of them can lose its effect without an error.
- **Let the model state the dependencies.** Rejected: a wrong statement would offer a change that cannot work alone.
- **Several independent proposals.** Rejected: accepting the first changes the canvas and makes the others stale.
- **Partial results without a model.** Rejected: rules that understood half a sentence may have misread it. They list every clause that failed instead.

## Consequences

Moving a node by hand after the proposal makes the set stale, as it does for the older card. Change sets are in memory and end with a restart.

Since [cards from the graph](../architecture/2026-12-26-cards-from-the-graph.md), a card that the rules built is translated again for each selection, and partial results without a model stay refused only while a clause is unread.
