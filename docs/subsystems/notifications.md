# Subsystem: Notifications (Telegram & Mattermost)

Reference contract for `backend/app/notifications/`, delivering operational alerts for trade executions, risk rejections, Kill Switch toggles, and ambiguous transport failures (`UNKNOWN_SUBMIT`).

## Channels and configuration

| Channel | Registry ID | Required env vars | Optional env vars |
|---|---|---|---|
| Telegram Bot API | `telegram` | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | — |
| Mattermost Incoming Webhook | `mattermost` | `MATTERMOST_WEBHOOK_URL` | `MATTERMOST_CHANNEL`, `MATTERMOST_USERNAME` (default `SignalLoom`) |

`GET /api/v1/notifications/channels` names the channels that are set up and counts the alerts no channel has delivered. It returns no credential. 설정 disables the test alert when there is none.

When no credentials are configured, `build_notifier(settings)` returns an empty `CompositeNotifier` (safe no-op for local development and CI).

## Fault-isolation and security invariants

1. **Never block or crash trading paths:** `CompositeNotifier.send()` catches and logs per-channel delivery errors so a Telegram or Mattermost outage cannot prevent `ExecutionEngine` or Kill Switch persistence from completing.
2. **Zero secret leakage:** `TelegramNotifier` and `MattermostNotifier` never include bot tokens or webhook URLs in raised `NotificationDeliveryError` messages or log entries.
3. **Structured events (`AlertEvent`):** All alerts carry typed `kind`, `severity` (`info` | `warning` | `critical`), `title`, `message`, `details`, and timezone-aware UTC `occurred_at_utc` ([B.2](../core-guidelines/backend.md#b2)).
4. **Korean on the phone:** `format_text` sends the severity, the title, the message and the time in Seoul. Titles and messages are Korean sentences built with [`wording.py`](../../backend/app/notifications/wording.py) and `refusal_words`. `tests/conftest.py` checks every alert that any test makes the app build. The broker's own Korean sentence is kept, and its codes stay in the log. IDs and codes go into `details`, which is stored and never sent.

## Retries

`DurableOutboxNotifier` stores every `warning` and `critical` alert, so that `GET /api/v1/owner-notices` can show it also without a channel (`delivery: no_channel`). `POST /api/v1/owner-notices/seen` marks what the owner has read. There is no other mark. `GET /api/v1/notifications/channels` counts the unseen alerts that a channel should have taken and did not; `no_channel` is no failure. Alerts from before the upgrade count as seen. `StrategyScheduler` retries stored alerts every 30 seconds in a task beside the strategy loop. An alert is given up after five attempts, except a watch notice, which is retried every 20 minutes until it arrives. Order and risk alerts are still sent inline, so each dead channel can delay the run that caused them by its five-second timeout.

## Emitted event kinds

- `order_submitted` (`info`)
- `order_cancelled` (`info`)
- `order_rejected_risk` (`warning`)
- `order_rejected_broker` (`warning`)
- `kill_switch_changed` (`critical` when activated, `warning` when disarmed)
- `kill_switch_blocked` (`critical`)
- `order_unknown_submit` (`critical`)
- `order_unknown_resolved` (`warning`)
- `order_unsettled` (`critical`): the broker does not say how an order of an earlier day ended, so its strategy cannot sell.
- `exit_unfilled` (`warning`, `critical` when nobody sells the rest), `exit_expired_unfilled` (`warning`)
- `sale_withheld` (`warning`): a person cancelled a sale in this app, so it is not repeated today.
- `sale_cancelled_elsewhere` (`warning`), `sale_given_up` (`critical`): [cancelled outside this app](risk-and-execution.md#orders-that-must-fill), once and too often.
- `shares_not_protected` (`critical` or `warning`), `outside_trading` (`warning`): [share ownership](ownership.md#what-the-owner-is-told)
- `strategy_order_cap` (`critical`)
- `own_shares_turned_on`, `hand_bought_shares_not_guarded`, `partly_guarded` (`warning`)
- `approval_expired` (`warning`)
- `radar_briefing` (`info`): sent at 08:30 local time before each KRX and US session. The scheduler starts one scan at 08:00. The briefing waits for that scan until 08:55 KST or 09:25 ET, then goes out with the previous scan and says so.
- `watch_triggered` (`warning`, so that the outbox retries a failed delivery)
