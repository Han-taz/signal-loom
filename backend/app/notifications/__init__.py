"""Notification adapters package."""

from app.notifications.base import (
    AlertEvent,
    AlertSeverity,
    CompositeNotifier,
    Notifier,
    register_notifier,
)
from app.notifications.slack import SlackNotifier
from app.notifications.telegram import NotificationDeliveryError, TelegramNotifier

__all__ = [
    "AlertEvent",
    "AlertSeverity",
    "CompositeNotifier",
    "NotificationDeliveryError",
    "Notifier",
    "SlackNotifier",
    "TelegramNotifier",
    "register_notifier",
]
