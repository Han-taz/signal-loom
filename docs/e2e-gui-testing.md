# Real GUI tests

**Out of date:** the scenarios target the screens before the desktop redesign of December 2026, and CI does not run them. Use `pnpm --dir frontend check:layout` until they are rewritten.

Use the [Hydrogen catalog](../scripts/e2e_gui/hydrogen-e2e-spec.json) for the scenario IDs, selectors, and expected states. The [agent prompt](../scripts/e2e_gui/hydrogen-agent-prompt.md) is the execution playbook. The runner tests the actual frontend and API, not fixtures. Offline harness tests are separate from [level 5 proof](verification.md).

## Choose the target

Use Node.js 22+ and an onboarded Ego Lite installation. Start the app as described in [development](development.md). Use a dedicated test profile with no SignalLoom preference overrides, an isolated paper database and no active scheduler or concurrent operators. Never point a loopback proxy at a shared backend. S2 temporarily stops all new orders and can send notifications. Backtest and scheduler audit records are retained; they are not schedules or workflows.

```sh
ego-browser skill
node --test scripts/e2e_gui/harness.test.mjs
export SIGNALLOOM_E2E_URL=http://127.0.0.1:3001
node scripts/e2e_gui/run_gui_e2e.mjs --suite all \
  --screenshot-dir /tmp/signalloom-e2e-proof \
  --json-report /tmp/signalloom-e2e-proof/report.json
```

The default API is the frontend's `/api/v1` proxy. If the frontend instead sends requests **directly** to port 8001, set `SIGNALLOOM_E2E_API_URL=http://127.0.0.1:8001`. The origin must match the GUI's API requests; use the same loopback hostname for both ports. The runner rejects redirects, non-paper status, ambiguous inventories (500 or more results), pre-existing `e2e-` IDs/names and an armed switch before a write suite. S2 also rejects enabled schedules.

For a deployment, use only the read-only suite. Choose one authorized host, not both by default:

```sh
unset SIGNALLOOM_E2E_API_URL
export SIGNALLOOM_E2E_URL=https://dev-loom.devshow.me  # or https://loom.devshow.me
node scripts/e2e_gui/run_gui_e2e.mjs --suite visual --headed \
  --screenshot-dir /tmp/loom-visual --json-report /tmp/loom-visual/report.json
```

Both hosts require same-origin API access and paper status. An access gateway, login redirect, unavailable API or live deployment blocks proof. Do not supply secrets, tunnel around the gateway, enable a schedule or run a backtest there. Even a backtest records a run. S1/S6 only toggle display preferences and restore the three original local storage entries.

## Run and interpret

| `--suite` | Cases per viewport | Expected passes | Backend writes |
|---|---|---:|---|
| `all` (default) | S1–S6 | 12 | Isolated local only |
| `dashboard` | S1, S2 | 4 | Owned halt and resume |
| `studio` | S3, S4, S5 | 6 | Temporary graphs, backtest, paused schedule and one dry run |
| `visual` | S1, S6 | 4 | None |

The [runner](../scripts/e2e_gui/run_gui_e2e.mjs) sends an absolute module URL and explicit options to `ego-browser nodejs`. It reuses one page in a dedicated task space. Default operation does not request focus. `--headed` brings the page forward. Ego Lite 2.2.1 exposes no separate Chromium headless launch flag; background execution still needs its browser runtime. The mobile pass emulates viewport metrics, not a physical phone.

[Scenarios](../scripts/e2e_gui/scenarios.mjs) install error and API observers before navigation, collect each document before reload, and check actual navigation and API status codes, positive visible geometry and root overflow. S4 uses the Samsung preset's 30 November 2026 daily samples, next-open fills and backend default fee model. It compares the returned decimal strings, vertex count and fills to the rendered report. S5 reads the saved policy and disabled state before Run Now, then checks the response and banner for zero submissions.

Exit 0 requires the whole selected matrix, no errors, and verified cleanup for writable runs. `passed` and `failed` count executed scenario/viewport pairs; `blocked` lists unexecuted pairs. `errors` includes infrastructure and final-state failures. `results` records HTTP traces, scenario errors, timings, colors and cleanup. `viewport_checks`, `console_errors` and `screenshots` carry the evidence. JSON goes to stdout and optionally `--json-report`. Keep captures private: account data can appear in screenshots or AX trees.

### Screenshot differences

Use a stable paper fixture and the same browser build, fonts, zoom, device scale and app build. Keep the approved baseline immutable. Use a **new**, nonexistent sibling directory for the comparison:

```sh
node scripts/e2e_gui/run_gui_e2e.mjs --suite visual \
  --baseline-dir /tmp/loom-approved --screenshot-dir /tmp/loom-candidate \
  --json-report /tmp/loom-candidate/report.json
```

The comparison requires byte-identical PNGs, not an agent's opinion. A missing file or any difference fails the case. For a pixel diagnostic with ImageMagick, run `magick compare -metric AE /tmp/loom-approved/S6-390x844-default.png /tmp/loom-candidate/S6-390x844-default.png /tmp/loom-diff.png`. Even PNG metadata or dynamic balances can change bytes; never approve a new baseline automatically. Avoid timestamped or randomly named scenarios for baselines.

## Native macOS evidence

Follow the [computer-use procedure](../scripts/e2e_gui/hydrogen-agent-prompt.md#computer-use) in a separate visible test window. The [native checker](../scripts/e2e_gui/check_native.mjs) requires five Orca JSON captures with fresh accessibility state, nonzero decoded screenshot dimensions and changed screenshot hashes between successive checkpoints. Native checks supplement the Chromium report; a native tree cannot prove CSS, runtime errors, mobile layout or DB state. Native actions do not submit forms, confirm halts or modify the backend.

## Failure and recovery

[Safety checks](../scripts/e2e_gui/safety.mjs) pin the browser's SignalLoom API fetches to the selected origin and allow one matching POST per action. Dashboard order submission, schedule enabling and any non-`DRY_RUN` save are outside the allowlist. For S2/S3/S5 a `finally` block disarms only the matching audit reason, deletes only the generated schedule then workflow, and re-reads state. A parent process retries cleanup for the in-progress case if the browser process fails. A failed cleanup stops further scenarios.

A hard process kill, network loss or a concurrent operator can prevent cleanup. Do not rerun or delete by prefix. On the same isolated instance, check `GET /api/v1/system/status`, `GET /api/v1/workflows?limit=500` and `GET /api/v1/schedules?limit=500`. Compare exact IDs, names and halt reason against the failed run. If ownership or mode is uncertain, stop and contact the operator. Have the owner remove only those fixtures and restore only a proven test halt. Require a fresh clean preflight and complete run before reporting success.
