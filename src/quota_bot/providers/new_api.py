"""NewApiClient implementation for new-api provider."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from quota_bot.providers.errors import ProviderError, Unsupported2FAError

DEFAULT_QUOTA_PER_UNIT = 500_000
TIMEOUT_SECONDS = 10.0
MAX_RETRIES = 2


logger = logging.getLogger(__name__)


def _sanitize_message(message: str | None, provider_key: str) -> str:
    """Sanitize error message to remove any sensitive data."""
    if message is None:
        return f"{provider_key}: unknown error"
    # Truncate long messages to prevent log flooding
    if len(message) > 200:
        message = message[:200] + "..."
    return f"{provider_key}: {message}"


def _is_base10_int_string(value: str) -> bool:
    """Check if string is a valid base-10 integer."""
    try:
        int(value)
        return True
    except ValueError:
        return False


class NewApiClient:
    """Async client for new-api provider."""

    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        access_token: str | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.username = username
        self._password = password
        self._access_token = access_token
        self._session_token: str | None = None
        self._user_id: int | None = None      # from login response data.id
        self._cookie_auth: bool = False  # True when using old Cookie Session auth
        self._quota_per_unit: int | None = None
        self._client: httpx.AsyncClient | None = None
        self._login_lock = asyncio.Lock()

    def _identity_key(self) -> str:
        """Return sanitized identity key for logging (no secrets)."""
        return f"new-api:{self.base_url}:{self.username}"

    def _get_auth_token(self) -> str | None:
        """Get the current auth token (session token takes priority)."""
        return self._session_token or self._access_token

    def _build_auth_headers(self) -> dict[str, str] | None:
        """Build auth headers for the configured auth method.

        Combines token (Authorization: Bearer) with the new-api-user header
        required by old one-api forks for session-based auth.
        Returns None when no auth info is available.
        """
        token = self._get_auth_token()
        headers: dict[str, str] = {}

        if token:
            headers["Authorization"] = f"Bearer {token}"

        if self._user_id is not None:
            headers["new-api-user"] = str(self._user_id)

        return headers if headers else None

    async def _ensure_client(self) -> httpx.AsyncClient:
        """Ensure HTTP client is initialized."""
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(TIMEOUT_SECONDS),
                limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
            )
        return self._client

    async def close(self) -> None:
        """Close the HTTP client."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def login(self, force: bool = False) -> None:
        """POST /api/user/login, store session token and user ID.

        Supports three authentication formats:
          - New format: response contains data.token (lm_ session token)
          - Old format (v0.12.x): no token, httpx stores Set-Cookie automatically
          - The old one-api fork also requires new-api-user header with data.id

        If access_token is provided, skip login and use it directly.
        Raises Unsupported2FAError if 2FA is required.
        Raises ProviderError on failure with sanitized message.
        """
        if self._access_token is not None and not force:
            return

        async with self._login_lock:
            if not force and self._access_token is not None:
                return
            if not force and self._session_token is not None:
                return
            if not force and self._cookie_auth:
                return
            client = await self._ensure_client()
            identity = self._identity_key()

            payload = {"username": self.username, "password": self._password}

            for attempt in range(MAX_RETRIES + 1):
                try:
                    response = await client.post(
                        f"{self.base_url}/api/user/login",
                        json=payload,
                    )
                    response.raise_for_status()
                    data = response.json()

                    success = data.get("success", False)
                    message = data.get("message")

                    if not success:
                        raise ProviderError(_sanitize_message(message, identity))

                    response_data = data.get("data")
                    if response_data is None:
                        raise ProviderError(f"{identity}: login response missing data")

                    if response_data.get("require_2fa"):
                        raise Unsupported2FAError(f"{identity}: 2FA is required but not supported in v1")

                    token = response_data.get("token")
                    user_id = response_data.get("id")
                    if user_id is not None:
                        self._user_id = user_id
                    if token:
                        self._session_token = token
                        self._cookie_auth = False
                        logger.info("%s: login successful (lm_ token)", identity)
                    else:
                        # Old format: no token. httpx stores Set-Cookie from
                        # login response automatically. Also need new-api-user
                        # header with data.id for the old one-api auth middleware.
                        self._session_token = None
                        self._cookie_auth = True
                        logger.info("%s: login successful (cookie session)", identity)
                    return
                except httpx.HTTPStatusError as e:
                    if attempt < MAX_RETRIES:
                        await self._short_backoff(attempt)
                        continue
                    raise ProviderError(f"{identity}: HTTP error {e.response.status_code}") from e
                except httpx.RequestError as e:
                    if attempt < MAX_RETRIES:
                        await self._short_backoff(attempt)
                        continue
                    raise ProviderError(f"{identity}: request failed: {e}") from e

    async def _short_backoff(self, attempt: int) -> None:
        """Short backoff delay between retries (100-300ms)."""
        import asyncio

        delay = 0.1 * (2**attempt)
        await asyncio.sleep(delay)

    async def fetch_status(self) -> int:
        """GET /api/status to get QuotaPerUnit for display conversion.

        Returns the quota_per_unit value, defaulting to 500000 if not available.
        Raises ProviderError on failure with sanitized message.
        """
        client = await self._ensure_client()
        identity = self._identity_key()

        for attempt in range(MAX_RETRIES + 1):
            try:
                response = await client.get(f"{self.base_url}/api/status")
                response.raise_for_status()
                data = response.json()

                system_status = data.get("system_status", {})
                quota_per_unit = system_status.get("quota_per_unit", DEFAULT_QUOTA_PER_UNIT)

                # Validate it's a reasonable integer
                if not isinstance(quota_per_unit, int) or quota_per_unit <= 0:
                    quota_per_unit = DEFAULT_QUOTA_PER_UNIT

                self._quota_per_unit = quota_per_unit
                logger.info(
                    "%s: fetched status, quota_per_unit=%d",
                    identity,
                    quota_per_unit,
                )
                return quota_per_unit

            except httpx.HTTPStatusError as e:
                if attempt < MAX_RETRIES:
                    await self._short_backoff(attempt)
                    continue
                raise ProviderError(f"{identity}: HTTP error {e.response.status_code}") from e
            except httpx.RequestError as e:
                if attempt < MAX_RETRIES:
                    await self._short_backoff(attempt)
                    continue
                raise ProviderError(f"{identity}: request failed: {e}") from e

    async def get_balance(self) -> int:
        """GET /api/user/self → return raw quota integer.

        Parses data.quota:
          - If int → return directly
          - If str and base-10 integer → normalize to int
          - If float, non-integer str, or null → raise ProviderError

        If 401 → attempt ONE relogin then retry ONCE.
        Raises ProviderError on failure with sanitized message.
        """
        return await self._fetch_balance(relogin_on_401=True)

    async def _fetch_balance(self, relogin_on_401: bool) -> int:
        """Internal balance fetch with optional 401 relogin logic."""
        client = await self._ensure_client()
        identity = self._identity_key()

        # Build auth headers — supports all formats:
        # - lm_ token or access_token -> Authorization: Bearer
        # - old Cookie Session (no token) -> new-api-user:<id> header
        headers = self._build_auth_headers()

        for attempt in range(MAX_RETRIES + 1):
            try:
                response = await client.get(
                    f"{self.base_url}/api/user/self",
                    headers=headers,
                )

                # Handle 401 Unauthorized
                if response.status_code == 401:
                    if relogin_on_401 and attempt == 0:
                        logger.info("%s: got 401, attempting relogin", identity)
                        await self.login(force=True)
                        # Rebuild headers with refreshed auth
                        headers = self._build_auth_headers()
                        continue
                    raise ProviderError(f"{identity}: authentication failed (401)")

                response.raise_for_status()
                resp_data = response.json()

                # Parse response
                success = resp_data.get("success", False)
                message = resp_data.get("message")

                if not success:
                    raise ProviderError(_sanitize_message(message, identity))

                data = resp_data.get("data")
                if data is None:
                    raise ProviderError(f"{identity}: balance response missing data")

                # Extract and validate quota
                quota = data.get("quota")
                normalized_quota = self._normalize_quota(quota, identity)

                logger.info("%s: fetched balance, quota=%d", identity, normalized_quota)
                return normalized_quota

            except httpx.HTTPStatusError as e:
                if attempt < MAX_RETRIES:
                    await self._short_backoff(attempt)
                    continue
                raise ProviderError(f"{identity}: HTTP error {e.response.status_code}") from e
            except httpx.RequestError as e:
                if attempt < MAX_RETRIES:
                    await self._short_backoff(attempt)
                    continue
                raise ProviderError(f"{identity}: request failed: {e}") from e

    def _normalize_quota(self, quota: Any, identity: str) -> int:
        """Normalize quota value to integer.

        Raises ProviderError if quota is invalid (float, non-integer string, null).
        """
        if quota is None:
            raise ProviderError(f"{identity}: quota is missing")

        if isinstance(quota, int):
            return quota

        if isinstance(quota, str):
            if _is_base10_int_string(quota):
                return int(quota)
            raise ProviderError(f"{identity}: quota is not a valid integer string: {quota!r}")

        # Float or other invalid types
        raise ProviderError(f"{identity}: quota has invalid type {type(quota).__name__}, expected int or str")

    async def get_display_balance(self, quota: int) -> float:
        """Convert raw quota to USD for display purposes only.

        This is INFORMATIONAL ONLY, never used for threshold comparison.
        """
        quota_per_unit = self._quota_per_unit or DEFAULT_QUOTA_PER_UNIT
        return quota / quota_per_unit
