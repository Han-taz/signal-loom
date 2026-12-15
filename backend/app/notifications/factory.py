"""Factory constructing CompositeNotifier from Settings."""

from __future__ import annotations

from app.config import Settings
from app.notifications.base import CompositeNotifier, Notifier
from app.notifications.mattermost import MattermostNotifier
from app.notifications.telegram import TelegramNotifier


def build_notifier(settings: Settings) -> CompositeNotifier:
    """Instantiate configured Telegram and/or Mattermost channels from Settings."""
    channels: list[Notifier] = []
    tg_token = settings.telegram_bot_token.get_secret_value()
    if tg_token and settings.telegram_chat_id:
        channels.append(
            TelegramNotifier(bot_token=tg_token, chat_id=settings.telegram_chat_id)
        )
    mm_url = settings.mattermost_webhook_url.get_secret_value()
    if mm_url:
        channels.append(
            MattermostNotifier(
                webhook_url=mm_url,
                channel=settings.mattermost_channel,
                username=settings.mattermost_username,
            )
        )
    return CompositeNotifier(channels)
