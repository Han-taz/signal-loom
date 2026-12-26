# Agent Note: Cards come from the graphs, not from the model

Status: implemented

## Problem

The second user test on the real model failed on edits by chat. "RSI가 200을 넘으면 팔아줘" gave an empty card and one that turned the existing sale around, with one button for both. A requested 200-day line was labelled as unasked, a stop came with a new size of 7%, and the reply said "적용했어요" for a change that nobody had applied. The read-back check had named most of these faults, but it still offered them, and it called every clause it could not read a doubt.

## Decision

- **A change is offered only when a clause asks for it.** The rules build what they can read. What a model may do with the rest is decided in [confirmed sentences](2026-12-26-confirmed-sentences.md).
- **The title is the difference between two graphs**, in the words of the reader. The model names nothing.
- **Protection needs explicit words.** A sale, a stop or the permission is weakened only when the clause names it and asks for that. Turning a rule around is never read out of vague words.
- **What cannot work gets a reason and a sentence that does**, without asking a model.
- **State comes from records.** A model's sentence about what was applied, saved or started is removed.

## Alternatives considered

- **Keep unasked changes as labelled rows.** Rejected: this was the design that failed. The owner reads "모두 적용", not the label.
- **Refuse every proposal that holds an unasked change.** Rejected: the real model adds one in many turns, and the user would get nothing for a clear request.
- **Ask a second model whether a change was asked for.** Rejected by the verification policy.
- **Fixed operations per card, as before.** Rejected for clauses the rules read: a target that shares the block of a stop then depended on it. The clause is translated again for each selection instead.

## Consequences

Which words count as being about a part of the strategy is a table in `asked_for.py`. `test_trusted_edits.py` applies every selection of the cards over the 45 shipped strategies.
