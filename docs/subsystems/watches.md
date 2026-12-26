# Subsystem: Watches

Reference contract for `backend/app/watch/`. A watch tells the user that a price or a time was reached. It never places an order. `scripts/verify_invariants.py` rejects an import of a broker adapter, the execution engine, or the scheduler from this package.

## Conditions

| Kind | Fields | Fires |
|---|---|---|
| `price` | `symbol`, `operator` (`gte` or `lte`), `price` | Once, on the first quote that meets the level in regular market hours |
| `time` | `at` (`HH:MM`), `timezone` (`Asia/Seoul` or `America/New_York`), `repeat` (`once` or `daily`) | At that wall-clock time, also on days when markets are closed |

A watch lives 30 days unless `expires_in_days` says otherwise, 90 at most. At most 20 watches are active; the insert checks this in its own transaction. The newest 100 finished watches are kept.

## Evaluation

`StrategyScheduler` calls `WatchService.tick()` on every loop, about every five seconds.

- Each pass asks for at most one quote, for the symbol that waited longest, and never asks for a symbol twice within 60 seconds. With 20 symbols a full round takes about 100 seconds. A price that touches the level between two quotes is missed.
- A failed quote is stored in `last_error`, and the watch stays active.
- Firing compares the condition again in the `UPDATE`, so a watch that was edited or deleted during its quote does not fire on the old level.
- A time that passed while the app was off fires at the next start, and the notice says that it is late.

## Notice

Firing stores `notice: pending` first. A task of its own then sends the notice, so a dead channel does not delay strategies. A crash in between repeats the notice and never drops it. `handed_over` means that it was delivered or is stored in the [outbox](notifications.md), which retries a watch notice until it arrives. If neither worked, the notice stays `pending` and the next pass sends it again. `no_channel` means no notification channel is set up, so the user sees the result only in the app.

## No alert by accident

A sentence to the agent can create or delete a watch in the same turn. In the AI pane only the send button and Enter in the message field send one. An example, a follow-up question and an earlier question that is asked again are put into the field, and an Enter key still held down does not count. The form under 감시 starts a watch with its button, not with Enter in a field.

## API

`GET`, `POST /api/v1/watches`, and `GET`, `PATCH`, `DELETE /api/v1/watches/{watch_id}`. A full list, an expiry before the requested time, or a change to a finished watch returns 422.

The [decision record](../../.agents/notes/implemented/feature/2026-12-25-watches.md) lists the rejected alternatives.
