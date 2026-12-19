"""Codex (ChatGPT OAuth) token storage, refresh, and RFC-style device-code login flow.

Follows the public OpenAI Codex CLI protocol (`codex-rs/login`):
- Device code start: `POST <issuer>/api/accounts/deviceauth/usercode`
- Verification URL: `<issuer>/codex/device`
- Device poll: `POST <issuer>/api/accounts/deviceauth/token` (403/404 pending, 429 slow_down)
- PKCE exchange: `POST <issuer>/oauth/token` (`grant_type=authorization_code`)
- Refresh: `POST <issuer>/oauth/token` (`grant_type=refresh_token`)
- Atomic mode-0600 persistence; never echoes secrets in errors or status responses.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ipaddress
import json
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from app.ai.models import (
    AIProviderError,
    CodexDeviceFailure,
    CodexDevicePending,
    CodexDeviceStatus,
    CodexSignedInInfo,
)

CODEX_CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
CODEX_DEFAULT_ISSUER = "https://auth.openai.com"
CODEX_REFRESH_URL = "https://auth.openai.com/oauth/token"
DEVICE_LOGIN_TIMEOUT = timedelta(minutes=15)
PROACTIVE_REFRESH_MARGIN = timedelta(minutes=5)
PROACTIVE_REFRESH_AGE = timedelta(days=8)
SLOW_DOWN_STEP_SECONDS = 5
DEFAULT_POLL_INTERVAL_SECONDS = 5
MAX_POLL_INTERVAL_SECONDS = 3600
MAX_PERSIST_ATTEMPTS = 5
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "host.docker.internal"})
_TAILSCALE_CGNAT = ipaddress.ip_network("100.64.0.0/10")


def _is_allowed_http_host(hostname: str) -> bool:
    """Allow plaintext HTTP only on loopback, private LAN, Tailscale CGNAT, or `.local`/`.ts.net`."""
    host = hostname.lower().rstrip(".")
    if host in _LOOPBACK_HOSTS or host.endswith(".local") or host.endswith(".ts.net"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return False
    if ip.is_loopback or ip.is_private:
        return True
    return isinstance(ip, ipaddress.IPv4Address) and ip in _TAILSCALE_CGNAT


def validate_provider_url(url: str) -> str:
    """Allow https URLs everywhere (except link-local metadata), or http strictly on loopback/LAN/Tailscale."""
    cleaned = url.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise AIProviderError("invalid_input", "Base URL must be a valid http(s) URL.")
    host = parsed.hostname.lower()
    # Always reject cloud instance metadata / link-local addresses even over https
    try:
        parsed_ip = ipaddress.ip_address(host)
        if parsed_ip.is_link_local:
            raise AIProviderError("invalid_input", "Link-local/metadata IP addresses are not allowed.")
    except ValueError:
        pass
    if parsed.scheme == "http" and not _is_allowed_http_host(host):
        raise AIProviderError(
            "invalid_input",
            "Plain http base URLs are only allowed on localhost, private LAN, or Tailscale; use https.",
        )
    if parsed.username or parsed.password:
        raise AIProviderError("invalid_input", "Base URL must not contain embedded credentials.")
    return cleaned


def default_codex_cli_token_path() -> str:
    """Return the Codex CLI default auth.json location (`$CODEX_HOME/auth.json` or `~/.codex/auth.json`)."""
    codex_home = os.environ.get("CODEX_HOME", "").strip()
    if codex_home:
        return str(Path(codex_home).expanduser() / "auth.json")
    return str(Path.home() / ".codex" / "auth.json")


def check_token_path_in_home(raw_path: str) -> Path:
    """Validate that a user-supplied Codex token path resolves strictly inside `$HOME`."""
    cleaned = raw_path.strip()
    if not cleaned:
        raise AIProviderError("invalid_input", "Token path must not be empty.")
    try:
        expanded = Path(cleaned).expanduser()
        resolved = expanded.resolve(strict=False)
        home = Path.home().resolve(strict=True)
    except OSError as exc:
        raise AIProviderError("invalid_input", "Token path cannot be resolved.") from exc
    if not resolved.is_relative_to(home) or resolved == home:
        raise AIProviderError("invalid_input", "Token path must be inside your home directory.")
    return resolved


@dataclass(frozen=True, slots=True)
class CodexAuthTokens:
    """In-memory ChatGPT Codex OAuth tokens (never logged or serialized to HTTP)."""

    access_token: str
    refresh_token: str
    account_id: str | None
    last_refresh: datetime | None


def _decode_jwt_claims(token: str) -> dict[str, Any] | None:
    parts = token.split(".")
    if len(parts) < 2 or not parts[1]:
        return None
    payload_b64 = parts[1]
    padding = "=" * (-len(payload_b64) % 4)
    try:
        raw = base64.urlsafe_b64decode(payload_b64 + padding)
        parsed: Any = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def jwt_expiry_utc(token: str) -> datetime | None:
    """Extract JWT `exp` claim as timezone-aware UTC datetime, or None."""
    claims = _decode_jwt_claims(token)
    if not claims:
        return None
    exp = claims.get("exp")
    if isinstance(exp, (int, float)) and exp > 0:
        return datetime.fromtimestamp(float(exp), tz=UTC)
    return None


def _id_token_info(id_token: str) -> tuple[str | None, str | None]:
    claims = _decode_jwt_claims(id_token)
    if not claims:
        return (None, None)
    email = claims.get("email") if isinstance(claims.get("email"), str) else None
    profile = claims.get("https://api.openai.com/profile")
    if email is None and isinstance(profile, dict):
        prof_email = profile.get("email")
        if isinstance(prof_email, str):
            email = prof_email
    auth_block = claims.get("https://api.openai.com/auth")
    account_id: str | None = None
    if isinstance(auth_block, dict):
        raw_acct = auth_block.get("chatgpt_account_id")
        if isinstance(raw_acct, str) and raw_acct.strip():
            account_id = raw_acct.strip()
    return (email, account_id)


def _atomic_write_json_0600(target: Path, payload: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.parent / f".{target.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    encoded = (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, encoded)
    except Exception:
        os.close(fd)
        tmp_path.unlink(missing_ok=True)
        raise
    else:
        os.close(fd)
    try:
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _parse_auth_dict(raw_text: str) -> dict[str, Any]:
    try:
        parsed: Any = json.loads(raw_text)
    except ValueError as exc:
        raise AIProviderError("provider_auth", "The Codex token file is not valid JSON.", status_code=401) from exc
    if not isinstance(parsed, dict):
        raise AIProviderError("provider_auth", "The Codex token file holds no ChatGPT sign-in.", status_code=401)
    return parsed


def _extract_tokens(data: dict[str, Any]) -> CodexAuthTokens:
    mode = data.get("auth_mode") or "chatgpt"
    tokens = data.get("tokens")
    if mode != "chatgpt" or not isinstance(tokens, dict):
        raise AIProviderError("provider_auth", "The Codex token file holds no ChatGPT sign-in.", status_code=401)
    access_token = tokens.get("access_token")
    refresh_token = tokens.get("refresh_token")
    if not isinstance(access_token, str) or not access_token.strip():
        raise AIProviderError("provider_auth", "The Codex token file is missing an access token.", status_code=401)
    if not isinstance(refresh_token, str):
        refresh_token = ""
    raw_acct = tokens.get("account_id")
    account_id = raw_acct.strip() if isinstance(raw_acct, str) and raw_acct.strip() else None
    last_refresh: datetime | None = None
    raw_last = data.get("last_refresh")
    if isinstance(raw_last, str) and raw_last.strip():
        try:
            parsed_dt = datetime.fromisoformat(raw_last.replace("Z", "+00:00"))
            last_refresh = parsed_dt.astimezone(UTC) if parsed_dt.tzinfo else parsed_dt.replace(tzinfo=UTC)
        except ValueError:
            last_refresh = None
    return CodexAuthTokens(
        access_token=access_token,
        refresh_token=refresh_token,
        account_id=account_id,
        last_refresh=last_refresh,
    )


def read_codex_auth(path: Path) -> CodexAuthTokens:
    """Read and parse a ChatGPT Codex auth.json file."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise AIProviderError("provider_auth", "The Codex token file cannot be read.", status_code=401) from exc
    return _extract_tokens(_parse_auth_dict(text))


def summarize_codex_signin(path: Path) -> CodexSignedInInfo | None:
    """Return non-secret account & expiry summary for an auth.json file, or None if absent/invalid."""
    if not path.is_file():
        return None
    try:
        raw = _parse_auth_dict(path.read_text(encoding="utf-8"))
        tokens = _extract_tokens(raw)
    except (OSError, AIProviderError):
        return None
    token_block = raw.get("tokens")
    id_token = token_block.get("id_token") if isinstance(token_block, dict) else ""
    email, id_acct = _id_token_info(id_token if isinstance(id_token, str) else "")
    account = email or id_acct or tokens.account_id
    exp = jwt_expiry_utc(tokens.access_token)
    return CodexSignedInInfo(
        account=account,
        expires_at_utc=exp.isoformat() if exp else None,
    )


def write_codex_signin(
    path: Path,
    *,
    id_token: str,
    access_token: str,
    refresh_token: str,
    now_utc: datetime | None = None,
) -> None:
    """Atomically store ChatGPT OAuth tokens in Codex auth.json schema (mode 0600)."""
    now = now_utc or datetime.now(UTC)
    _, account_id = _id_token_info(id_token)
    payload: dict[str, Any] = {
        "auth_mode": "chatgpt",
        "OPENAI_API_KEY": None,
        "tokens": {
            "id_token": id_token,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "account_id": account_id,
        },
        "last_refresh": now.isoformat(),
    }
    _atomic_write_json_0600(path, payload)


def needs_proactive_refresh(tokens: CodexAuthTokens, *, now_utc: datetime | None = None) -> bool:
    """Return True if access token expires within 5 minutes or last_refresh is >8 days old."""
    now = now_utc or datetime.now(UTC)
    exp = jwt_expiry_utc(tokens.access_token)
    if exp is not None:
        return exp <= (now + PROACTIVE_REFRESH_MARGIN)
    if tokens.last_refresh is not None:
        return (now - tokens.last_refresh) >= PROACTIVE_REFRESH_AGE
    return False


def persist_refreshed_tokens(
    path: Path,
    *,
    spent_refresh_token: str,
    new_access_token: str,
    new_refresh_token: str | None = None,
    new_id_token: str | None = None,
    now_utc: datetime | None = None,
) -> CodexAuthTokens:
    """CAS write-back for refreshed Codex tokens; if another writer already rotated, theirs wins."""
    now = now_utc or datetime.now(UTC)
    for _ in range(MAX_PERSIST_ATTEMPTS):
        raw_text = path.read_text(encoding="utf-8")
        data = _parse_auth_dict(raw_text)
        current = _extract_tokens(data)
        if current.refresh_token != spent_refresh_token:
            return current
        token_block = dict(data.get("tokens") or {})
        token_block["access_token"] = new_access_token
        if new_refresh_token:
            token_block["refresh_token"] = new_refresh_token
        if new_id_token:
            token_block["id_token"] = new_id_token
        updated = dict(data)
        updated["tokens"] = token_block
        updated["last_refresh"] = now.isoformat()
        latest_text = path.read_text(encoding="utf-8")
        if latest_text == raw_text:
            _atomic_write_json_0600(path, updated)
            return _extract_tokens(updated)
    raise AIProviderError("provider_error", "The refreshed Codex sign-in could not be saved.", status_code=502)


class CodexDeviceLoginManager:
    """Manages one ChatGPT Codex device-code OAuth login flow at a time."""

    def __init__(
        self,
        *,
        signin_file: Path,
        on_signin_changed: Callable[[], None],
        issuer: str | None = None,
        min_interval_seconds: float = 1.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        raw_issuer = issuer or os.environ.get("CODEX_ISSUER_URL_OVERRIDE", "").strip() or CODEX_DEFAULT_ISSUER
        self._issuer = validate_provider_url(raw_issuer)
        self._signin_file = signin_file
        self._on_signin_changed = on_signin_changed
        self._min_interval_seconds = max(0.05, min_interval_seconds)
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(timeout=30.0)
        self._pending: CodexDevicePending | None = None
        self._failure: CodexDeviceFailure | None = None
        self._poll_task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

    async def status(self) -> CodexDeviceStatus:
        flow: CodexDevicePending | CodexDeviceFailure | None = self._pending or self._failure
        return CodexDeviceStatus(
            signed_in=summarize_codex_signin(self._signin_file),
            flow=flow,
        )

    async def start(self) -> CodexDevicePending:
        async with self._lock:
            if self._pending is not None and self._poll_task is not None and not self._poll_task.done():
                return self._pending
            self._failure = None
            try:
                resp = await self._client.post(
                    f"{self._issuer}/api/accounts/deviceauth/usercode",
                    json={"client_id": CODEX_CLIENT_ID},
                )
            except httpx.HTTPError as exc:
                raise AIProviderError(
                    "provider_error",
                    "The ChatGPT sign-in server could not be reached.",
                    status_code=502,
                ) from exc
            if resp.status_code == 404:
                raise AIProviderError(
                    "provider_error",
                    "Device code sign-in is not enabled on the issuer.",
                    status_code=502,
                )
            if resp.status_code >= 400:
                raise AIProviderError(
                    "provider_error",
                    f"Requesting a Codex sign-in code failed (HTTP {resp.status_code}).",
                    status_code=502,
                )
            try:
                body: Any = resp.json()
            except ValueError as exc:
                raise AIProviderError("provider_error", "Invalid sign-in code response.", status_code=502) from exc
            if not isinstance(body, dict):
                raise AIProviderError("provider_error", "Invalid sign-in code response.", status_code=502)
            device_auth_id = str(body.get("device_auth_id", "")).strip()
            user_code = str(body.get("user_code") or body.get("usercode") or "").strip()
            if not device_auth_id or not user_code:
                raise AIProviderError("provider_error", "Sign-in server omitted device code.", status_code=502)
            raw_interval = body.get("interval", DEFAULT_POLL_INTERVAL_SECONDS)
            try:
                parsed_interval = int(str(raw_interval).strip())
            except ValueError:
                parsed_interval = DEFAULT_POLL_INTERVAL_SECONDS
            interval_seconds = max(1, min(parsed_interval, MAX_POLL_INTERVAL_SECONDS))
            deadline = datetime.now(UTC) + DEVICE_LOGIN_TIMEOUT
            pending = CodexDevicePending(
                verification_url=f"{self._issuer}/codex/device",
                user_code=user_code,
                expires_at_utc=deadline.isoformat(),
                interval_seconds=interval_seconds,
            )
            self._pending = pending
            self._poll_task = asyncio.create_task(
                self._poll_until_complete(
                    device_auth_id=device_auth_id,
                    user_code=user_code,
                    interval_seconds=interval_seconds,
                    deadline=deadline,
                )
            )
            return pending

    async def _poll_until_complete(
        self,
        *,
        device_auth_id: str,
        user_code: str,
        interval_seconds: int,
        deadline: datetime,
    ) -> None:
        current_interval = interval_seconds
        consecutive_net_errors = 0
        try:
            while True:
                now = datetime.now(UTC)
                remaining = (deadline - now).total_seconds()
                if remaining <= 0:
                    self._pending = None
                    self._failure = CodexDeviceFailure(
                        reason="expired",
                        message="The Codex sign-in code expired. Start again.",
                    )
                    return

                try:
                    resp = await self._client.post(
                        f"{self._issuer}/api/accounts/deviceauth/token",
                        json={"device_auth_id": device_auth_id, "user_code": user_code},
                    )
                except httpx.HTTPError:
                    consecutive_net_errors += 1
                    wait_s = min(
                        remaining,
                        max(float(current_interval), self._min_interval_seconds)
                        * (2 ** min(consecutive_net_errors - 1, 3)),
                    )
                    await asyncio.sleep(wait_s)
                    continue

                if 200 <= resp.status_code < 300:
                    await self._exchange_and_store(resp)
                    self._pending = None
                    self._failure = None
                    self._on_signin_changed()
                    return

                if resp.status_code == 429:
                    consecutive_net_errors = 0
                    current_interval = min(current_interval + SLOW_DOWN_STEP_SECONDS, MAX_POLL_INTERVAL_SECONDS)
                    if self._pending is not None:
                        self._pending = self._pending.model_copy(update={"interval_seconds": current_interval})
                elif resp.status_code in {403, 404}:
                    consecutive_net_errors = 0
                elif resp.status_code >= 500:
                    consecutive_net_errors += 1
                else:
                    self._pending = None
                    self._failure = CodexDeviceFailure(
                        reason="rejected",
                        message=f"The sign-in was not approved (HTTP {resp.status_code}).",
                    )
                    return

                backoff = 2 ** min(max(consecutive_net_errors - 1, 0), 3)
                wait_s = min(remaining, max(float(current_interval), self._min_interval_seconds) * backoff)
                await asyncio.sleep(wait_s)
        except asyncio.CancelledError:
            raise
        except AIProviderError as exc:
            self._pending = None
            self._failure = CodexDeviceFailure(reason="error", message=exc.message)
        except Exception:
            self._pending = None
            self._failure = CodexDeviceFailure(reason="error", message="The Codex sign-in failed unexpectedly.")

    async def _exchange_and_store(self, poll_resp: httpx.Response) -> None:
        try:
            approved: Any = poll_resp.json()
        except ValueError as exc:
            raise AIProviderError("provider_error", "Invalid device approval payload.", status_code=502) from exc
        if not isinstance(approved, dict):
            raise AIProviderError("provider_error", "Invalid device approval payload.", status_code=502)
        auth_code = str(approved.get("authorization_code", "")).strip()
        code_verifier = str(approved.get("code_verifier", "")).strip()
        if not auth_code or not code_verifier:
            raise AIProviderError("provider_error", "Approval response omitted PKCE verifier.", status_code=502)

        try:
            exchange_resp = await self._client.post(
                f"{self._issuer}/oauth/token",
                data={
                    "grant_type": "authorization_code",
                    "client_id": CODEX_CLIENT_ID,
                    "code": auth_code,
                    "redirect_uri": f"{self._issuer}/deviceauth/callback",
                    "code_verifier": code_verifier,
                },
            )
        except httpx.HTTPError as exc:
            raise AIProviderError("provider_error", "Token exchange request failed.", status_code=502) from exc
        if exchange_resp.status_code >= 400:
            raise AIProviderError(
                "provider_auth",
                f"Exchanging Codex sign-in tokens failed (HTTP {exchange_resp.status_code}).",
                status_code=401,
            )
        try:
            token_data: Any = exchange_resp.json()
        except ValueError as exc:
            raise AIProviderError("provider_error", "Invalid token exchange response.", status_code=502) from exc
        if not isinstance(token_data, dict):
            raise AIProviderError("provider_error", "Invalid token exchange response.", status_code=502)
        id_token = str(token_data.get("id_token", "")).strip()
        access_token = str(token_data.get("access_token", "")).strip()
        refresh_token = str(token_data.get("refresh_token", "")).strip()
        if not id_token or not access_token or not refresh_token:
            raise AIProviderError("provider_error", "Token exchange response was incomplete.", status_code=502)
        write_codex_signin(
            self._signin_file,
            id_token=id_token,
            access_token=access_token,
            refresh_token=refresh_token,
        )

    async def cancel(self) -> CodexDeviceStatus:
        async with self._lock:
            task = self._poll_task
            self._poll_task = None
            self._pending = None
            self._failure = None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        return await self.status()

    async def sign_out(self) -> CodexDeviceStatus:
        await self.cancel()
        self._signin_file.unlink(missing_ok=True)
        self._on_signin_changed()
        return await self.status()

    async def close(self) -> None:
        await self.cancel()
        if self._owns_client:
            await self._client.aclose()
