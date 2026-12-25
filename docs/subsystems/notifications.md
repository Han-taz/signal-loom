# Subsystem: Notifications (Telegram & Mattermost)

Reference contract for `backend/app/notifications/`, delivering operational alerts for trade executions, risk rejections, Kill Switch toggles, and ambiguous transport failures (`UNKNOWN_SUBMIT`).

## Channels and configuration

| Channel | Registry ID | Required env vars | Optional env vars |
|---|---|---|---|
| Telegram Bot API | `telegram` | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | — |
| Mattermost Incoming Webhook | `mattermost` | `MATTERMOST_WEBHOOK_URL` | `MATTERMOST_CHANNEL`, `MATTERMOST_USERNAME` (default `SignalLoom`) |

When no credentials are configured, `build_notifier(settings)` returns an empty `CompositeNotifier` (safe no-op for local development and CI).

## Fault-isolation and security invariants

1. **Never block or crash trading paths:** `CompositeNotifier.send()` catches and logs per-channel delivery errors so a Telegram or Mattermost outage cannot prevent `ExecutionEngine` or Kill Switch persistence from completing.
2. **Zero secret leakage:** `TelegramNotifier` and `MattermostNotifier` never include bot tokens or webhook URLs in raised `NotificationDeliveryError` messages or log entries.
3. **Structured events (`AlertEvent`):** All alerts carry typed `kind`, `severity` (`info` | `warning` | `critical`), `title`, `message`, `details`, and timezone-aware UTC `occurred_at_utc` ([B.2](../core-guidelines/backend.md#b2)).

## Emitted event kinds

- `order_submitted` (`info`)
- `order_cancelled` (`info`)
- `order_rejected_risk` (`warning`)
- `order_rejected_broker` (`warning`)
- `kill_switch_changed` (`critical` when activated, `warning` when disarmed)
- `kill_switch_blocked` (`critical`)
- `order_unknown_submit` (`critical`)
- `order_unknown_resolved` (`warning`)
