"""Slack Incoming Webhook notifier with secret redaction."""

from __future__ import annotations

import httpx

from app.notifications.base import AlertEvent, register_notifier
from app.notifications.telegram import NotificationDeliveryError


@register_notifier("slack")
class SlackNotifier:
    """Delivers SignalLoom alerts to a Slack Incoming Webhook."""

    def __init__(
        self,
        *,
        webhook_url: str,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if not webhook_url:
            raise ValueError("SlackNotifier requires a non-empty webhook_url.")
        self._webhook_url = webhook_url
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=5.0)

    @property
    def name(self) -> str:
        return "slack"

    async def send(self, event: AlertEvent) -> None:
        payload = {"text": event.format_text()}
        try:
            resp = await self._client.post(self._webhook_url, json=payload)
        except httpx.HTTPError as exc:
            # Never expose webhook secret URL in diagnostics
            raise NotificationDeliveryError(
                f"Slack webhook transport failure: {exc.__class__.__name__}"
            ) from exc

        if resp.status_code < 200 or resp.status_code >= 300:
            raise NotificationDeliveryError(
                f"Slack webhook rejected message with HTTP {resp.status_code}"
            )

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()
