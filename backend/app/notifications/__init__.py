"""Notification adapters package."""

from app.notifications.base import (
    AlertEvent,
    AlertSeverity,
    CompositeNotifier,
    Notifier,
    register_notifier,
)
from app.notifications.mattermost import MattermostNotifier
from app.notifications.telegram import NotificationDeliveryError, TelegramNotifier

__all__ = [
    "AlertEvent",
    "AlertSeverity",
    "CompositeNotifier",
    "MattermostNotifier",
    "NotificationDeliveryError",
    "Notifier",
    "TelegramNotifier",
    "register_notifier",
]
