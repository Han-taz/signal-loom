"""Telegram Bot API notifier with secret redaction."""

from __future__ import annotations

import httpx

from app.notifications.base import AlertEvent, register_notifier


class NotificationDeliveryError(Exception):
    """Raised when an external notification channel rejects delivery."""


@register_notifier("telegram")
class TelegramNotifier:
    """Delivers SignalLoom alerts to a Telegram chat via Bot API."""

    def __init__(
        self,
        *,
        bot_token: str,
        chat_id: str,
        http_client: httpx.AsyncClient | None = None,
        api_base_url: str = "https://api.telegram.org",
    ) -> None:
        if not bot_token or not chat_id:
            raise ValueError("TelegramNotifier requires both bot_token and chat_id.")
        self._bot_token = bot_token
        self._chat_id = chat_id
        self._api_base_url = api_base_url.rstrip("/")
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=5.0)

    @property
    def name(self) -> str:
        return "telegram"

    async def send(self, event: AlertEvent) -> None:
        url = f"{self._api_base_url}/bot{self._bot_token}/sendMessage"
        payload = {
            "chat_id": self._chat_id,
            "text": event.format_text(),
            "disable_web_page_preview": True,
        }
        try:
            resp = await self._client.post(url, json=payload)
        except httpx.HTTPError as exc:
            # Never include bot_token or full URL in exception messages
            raise NotificationDeliveryError(
                f"Telegram transport failure: {exc.__class__.__name__}"
            ) from exc

        if resp.status_code != 200:
            raise NotificationDeliveryError(
                f"Telegram API rejected message with HTTP {resp.status_code}"
            )

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()
