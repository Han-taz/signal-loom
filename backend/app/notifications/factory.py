"""Factory constructing CompositeNotifier from Settings."""

from __future__ import annotations

from app.config import Settings
from app.notifications.base import CompositeNotifier, Notifier
from app.notifications.slack import SlackNotifier
from app.notifications.telegram import TelegramNotifier


def build_notifier(settings: Settings) -> CompositeNotifier:
    """Instantiate configured Telegram and/or Slack channels from Settings."""
    channels: list[Notifier] = []
    tg_token = settings.telegram_bot_token.get_secret_value()
    if tg_token and settings.telegram_chat_id:
        channels.append(
            TelegramNotifier(bot_token=tg_token, chat_id=settings.telegram_chat_id)
        )
    slack_url = settings.slack_webhook_url.get_secret_value()
    if slack_url:
        channels.append(SlackNotifier(webhook_url=slack_url))
    return CompositeNotifier(channels)
