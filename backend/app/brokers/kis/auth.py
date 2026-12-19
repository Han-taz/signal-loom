"""Persistent OAuth token manager for KIS with single-flight async locking."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import httpx

from app.brokers.kis.schemas import KisOAuthTokenPayload
from app.db.store import StateStore
from app.domain.errors import BrokerAuthError, BrokerUnavailableError
from app.domain.models import TradingMode

TOKEN_RENEWAL_BUFFER = timedelta(hours=1)
TOKEN_KIND_REST = "oauth_access_token"


class KISTokenManager:
    """Caches KIS 24h OAuth tokens durably in StateStore to prevent daily issuance bans."""

    def __init__(
        self,
        *,
        mode: TradingMode,
        base_url: str,
        app_key: str,
        app_secret: str,
        store: StateStore,
        client: httpx.AsyncClient,
    ) -> None:
        self._mode = mode
        self._base_url = base_url.rstrip("/")
        self._app_key = app_key
        self._app_secret = app_secret
        self._store = store
        self._client = client
        self._lock = asyncio.Lock()

    async def get_token(
        self,
        *,
        force_refresh: bool = False,
        failed_token: str | None = None,
    ) -> str:
        """Return a valid cached token, deduplicating concurrent refresh storms (P1-03)."""
        async with self._lock:
            now = datetime.now(UTC)
            cached = await self._store.get_cached_token("kis", self._mode, TOKEN_KIND_REST)
            if cached is not None:
                token_value, expires_at = cached
                is_fresh = expires_at - now > TOKEN_RENEWAL_BUFFER
                if not force_refresh and is_fresh:
                    return token_value
                # Single-flight dedup: another coroutine already refreshed past failed_token
                if force_refresh and failed_token is not None and token_value != failed_token and is_fresh:
                    return token_value

            return await self._issue_new_token(now)

    async def _issue_new_token(self, now_utc: datetime) -> str:
        url = f"{self._base_url}/oauth2/tokenP"
        payload = {
            "grant_type": "client_credentials",
            "appkey": self._app_key,
            "appsecret": self._app_secret,
        }
        try:
            resp = await self._client.post(url, json=payload)
        except httpx.HTTPError as exc:
            raise BrokerUnavailableError(f"KIS token request transport failure: {exc}") from exc

        if resp.status_code >= 500:
            raise BrokerUnavailableError(f"KIS token endpoint returned HTTP {resp.status_code}")
        if resp.status_code != 200:
            raise BrokerAuthError(f"KIS token issuance rejected with HTTP {resp.status_code}")

        parsed = KisOAuthTokenPayload.model_validate(resp.json())
        expires_at = now_utc + timedelta(seconds=parsed.expires_in)
        await self._store.save_cached_token(
            "kis", self._mode, TOKEN_KIND_REST, parsed.access_token, expires_at
        )
        return parsed.access_token
