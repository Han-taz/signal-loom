"""Mattermost Incoming Webhook notifier with secret redaction."""

from __future__ import annotations

import httpx

from app.notifications.base import AlertEvent, register_notifier
from app.notifications.telegram import NotificationDeliveryError


@register_notifier("mattermost")
class MattermostNotifier:
    """Delivers SignalLoom alerts to a Mattermost Incoming Webhook."""

    def __init__(
        self,
        *,
        webhook_url: str,
        channel: str = "",
        username: str = "SignalLoom",
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if not webhook_url:
            raise ValueError("MattermostNotifier requires a non-empty webhook_url.")
        self._webhook_url = webhook_url
        self._channel = channel.strip()
        self._username = username.strip() or "SignalLoom"
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=5.0)

    @property
    def name(self) -> str:
        return "mattermost"

    async def send(self, event: AlertEvent) -> None:
        payload: dict[str, str] = {
            "username": self._username,
            "text": event.format_text(),
        }
        if self._channel:
            payload["channel"] = self._channel

        try:
            resp = await self._client.post(self._webhook_url, json=payload)
        except httpx.HTTPError as exc:
            # Never expose Mattermost webhook secret token/URL in diagnostics
            raise NotificationDeliveryError(
                f"Mattermost webhook transport failure: {exc.__class__.__name__}"
            ) from exc

        if resp.status_code < 200 or resp.status_code >= 300:
            raise NotificationDeliveryError(
                f"Mattermost webhook rejected message with HTTP {resp.status_code}"
            )

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()
