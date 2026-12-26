"""One rule for `temperature`, shared by every completion request."""

from __future__ import annotations

from typing import Any

import httpx


class CompletionSender:
    """Posts completions with temperature 0, and without it for models that refuse the setting.

    Newer Claude and OpenAI reasoning models answer 400 when `temperature` is sent. The model is
    remembered, so only its first request is sent twice.
    """

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client
        self._without_temperature: set[str] = set()

    async def post(
        self, url: str, *, headers: dict[str, str], body: dict[str, Any], **options: Any
    ) -> httpx.Response:
        model = str(body.get("model", ""))
        if model not in self._without_temperature:
            response = await self._client.post(
                url, headers=headers, json={**body, "temperature": 0}, **options
            )
            if response.status_code != 400 or "temperature" not in response.text.lower():
                return response
            self._without_temperature.add(model)
        return await self._client.post(url, headers=headers, json=body, **options)
