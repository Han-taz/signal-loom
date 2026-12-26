# Agent Note: Quant jobs on worker processes and a verdict per revision

Status: implemented

## Problem

Validating a strategy takes at least three engine runs and a few thousand resampled paths, about three seconds of pure Python for ten years of one symbol. A parameter map takes up to 225 runs. The API process also hosts the scheduler that trades, so this work cannot run there. The result must survive a reload, belong to one version of the rule, and count how many versions were tried.

## Decision

`QuantJobService` belongs to the application lifespan. It takes one job at a time from SQLite and starts a pool of spawned processes for that job. Workers get a file of bars and a `JobPlan`, drop every environment variable they do not need, and return Pydantic models. They have no database, broker or credentials.

Three tables hold the state:

| Table | Key | Purpose |
|---|---|---|
| `quant_jobs` | input hash | Plan, progress and result. Same input, same job |
| `quant_trials` | strategy ID, version hash, assumptions | One Sharpe per attempt for the deflated Sharpe, and the last day it showed |
| `quant_verdicts` | strategy ID, revision | Summary of the validation that belongs to a revision |

The version hash is the one Shadow Arena uses: nodes, settings and connections, not names or positions. The verdict itself is computed when it is read, because its attempt count and parameter map change after the validation.

A job never loads prices. It refuses with `history_not_loaded`, and the backfill worker has its own queue, so a slow broker cannot hold up a test.

## Alternatives considered

- **Threads.** Rejected: the work is pure Python, so four threads are as slow as one and slow the scheduler down.
- **One long-lived pool.** Rejected: four idle interpreters hold memory on a small server all day, and cancelling a run would need a protocol inside the worker. A pool per job restarts its interpreters each time and cancels by terminating them.
- **Bars as process arguments.** Rejected after measuring it: starting a process writes its arguments to a pipe and waits for the child, which blocked the event loop for up to one second. A temporary file does not.
- **Celery or Redis.** Rejected: one user and one job at a time.
- **One verdict row per job, without revisions.** Rejected: the strategy list needs the newest verdict of each strategy and must show when it no longer matches the rule.
- **Separate jobs for performance, random entry, bootstrap and cost stress.** Rejected: all four start from the same engine run, and the screen needs them together.
- **Storing the newest validation of a revision as its verdict, whatever its settings.** Rejected after review: a run that ended before a loss replaced `review` with `paper_ready`, and rerunning the default did not bring it back.
- **Refusing other settings.** Rejected: "what if costs were double" is a fair question. The answer is labelled and counts as an attempt.
- **Counting every map cell as an attempt.** Rejected after calibration: running the recommended robustness check then turned four of twelve ready strategies to review, although nothing had been picked from the map. Cells count once a version is chosen after them.

## Consequences

- A result is tied to `ENGINE_VERSION`. Forgetting to raise it after a change in the engine or statistics serves old numbers.
- A second job waits for the first. Validations overtake queued maps, but a running one is not interrupted.
- Verdicts older than the newest per strategy keep their summary but can lose their curves when old jobs are deleted.
- Copying a strategy to a new ID resets its attempt count.
