"""Sub2Api provider async client."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from quota_bot.providers.errors import ProviderError, Unsupported2FAError

logger = logging.getLogger(__name__)

# 10s timeout, 2 retries with short backoff
DEFAULT_TIMEOUT = 10.0
DEFAULT_RETRIES = 2
RETRY_BACKOFF_FACTOR = 0.5  # seconds


class Sub2ApiClient:
    """Async client for sub2api provider."""

    def __init__(self, base_url: str, email: str, password: str, instance_name: str = "default"):
        """Initialize the client.

        Args:
            base_url: API base URL (e.g. "https://crs.example.com")
            email: Account email
            password: Account password (stored for relogin, NEVER logged)
            instance_name: Instance name for logging identity
        """
        self.base_url = base_url.rstrip("/")
        self.email = email
        self._password = password  # stored for relogin, NEVER logged
        self._instance_name = instance_name
        self._access_token: str | None = None
        self._refresh_token: str | None = None
        self._client: httpx.AsyncClient | None = None
        self._login_lock = asyncio.Lock()

    def _identity_key(self, account_name: str | None = None) -> str:
        """Return provider identity key for logging."""
        account = account_name or self.email
        return f"sub2api:{self._instance_name}:{account}"

    def _log(self, level: int, msg: str, *args: Any, **kwargs: Any) -> None:
        """Log with identity key prepended."""
        identity = self._identity_key()
        formatted = msg % args if args else msg
        logger.log(level, "%s: %s", identity, formatted, **kwargs)

    async def _get_client(self) -> httpx.AsyncClient:
        """Get or create the HTTP client."""
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=DEFAULT_TIMEOUT)
        return self._client

    async def close(self) -> None:
        """Close the HTTP client."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def login(self, force: bool = False) -> None:
        """POST /api/v1/auth/login, store access/refresh tokens."""
        async with self._login_lock:
            if not force and self._access_token is not None and self._refresh_token is not None:
                return

            client = await self._get_client()
            url = f"{self.base_url}/api/v1/auth/login"
            body = {"email": self.email, "password": self._password}

            self._log(logging.INFO, "Attempting login")

            response = await client.post(url, json=body)

            if response.status_code == 400:
                self._log(logging.WARNING, "Login bad request")
                raise ProviderError("Login request format is invalid")

            if response.status_code == 401:
                self._log(logging.WARNING, "Login credentials rejected")
                raise ProviderError("Invalid email or password")

            if response.status_code == 403:
                self._log(logging.WARNING, "Admin-only mode")
                raise ProviderError("Admin-only mode is active")

            if response.status_code != 200:
                self._log(logging.ERROR, "Unexpected HTTP %s during login", response.status_code)
                raise ProviderError(f"Unexpected response during login: HTTP {response.status_code}")

            data = response.json()

            if data.get("code") == 0 and data.get("data", {}).get("requires_2fa") is True:
                self._log(logging.WARNING, "2FA required but unsupported")
                raise Unsupported2FAError("2FA is required but not supported in v1")

            if data.get("code") != 0:
                msg = data.get("message", "Login failed")
                self._log(logging.WARNING, "Login failed: %s", msg)
                raise ProviderError(f"Login failed: {msg}")

            tokens = data.get("data", {})
            access_token = tokens.get("access_token")
            refresh_token = tokens.get("refresh_token")

            if not access_token or not refresh_token:
                self._log(logging.ERROR, "Login response missing tokens")
                raise ProviderError("Login response missing access or refresh token")

            self._access_token = access_token
            self._refresh_token = refresh_token
            self._log(logging.INFO, "Login successful")

    async def _refresh(self) -> bool:
        """Try to refresh tokens. Returns True if successful."""
        if not self._refresh_token:
            self._log(logging.DEBUG, "No refresh token available")
            return False

        client = await self._get_client()
        url = f"{self.base_url}/api/v1/auth/refresh"
        body = {"refresh_token": self._refresh_token}

        self._log(logging.INFO, "Attempting token refresh")

        try:
            response = await client.post(url, json=body)
        except httpx.TimeoutException:
            self._log(logging.WARNING, "Token refresh timed out")
            return False
        except httpx.HTTPError as e:
            self._log(logging.WARNING, "Token refresh HTTP error: %s", e)
            return False

        if response.status_code != 200:
            self._log(logging.WARNING, "Token refresh failed with HTTP %s", response.status_code)
            return False

        data = response.json()

        if data.get("code") != 0:
            msg = data.get("message", "Refresh failed")
            self._log(logging.WARNING, "Token refresh failed: %s", msg)
            return False

        tokens = data.get("data", {})
        access_token = tokens.get("access_token")
        refresh_token = tokens.get("refresh_token")

        if not access_token or not refresh_token:
            self._log(logging.ERROR, "Refresh response missing tokens")
            return False

        self._access_token = access_token
        self._refresh_token = refresh_token
        self._log(logging.INFO, "Token refresh successful")
        return True

    async def _relogin(self) -> None:
        """Perform a full relogin."""
        self._log(logging.INFO, "Performing full relogin")
        await self.login(force=True)

    async def _refresh_or_relogin(self) -> bool:
        """Try refresh first; if fails, do full relogin. Returns True if successful."""
        if await self._refresh():
            return True

        self._log(logging.INFO, "Refresh failed, attempting relogin")
        try:
            await self._relogin()
            return True
        except Exception as e:
            self._log(logging.ERROR, "Relogin failed: %s", e)
            return False

    async def get_balance(self) -> float:
        """GET /api/v1/auth/me → return USD float balance.

        On 401, attempts exactly one refresh-or-relogin retry.
        """
        balance = await self._fetch_balance()
        if balance is not None:
            return balance

        # 401 or parse error - try refresh/relogin once
        self._log(logging.INFO, "Balance fetch failed, attempting refresh/relogin")
        if await self._refresh_or_relogin():
            balance = await self._fetch_balance()
            if balance is not None:
                return balance

        raise ProviderError("Failed to fetch balance after refresh/relogin")

    async def _fetch_balance(self) -> float | None:
        """Fetch balance from /api/v1/auth/me. Returns None on 401."""
        if not self._access_token:
            self._log(logging.DEBUG, "No access token, need to login first")
            # Trigger login
            await self.login()
            return await self._fetch_balance()

        client = await self._get_client()
        url = f"{self.base_url}/api/v1/auth/me"
        headers = {"Authorization": f"Bearer {self._access_token}"}

        try:
            response = await client.get(url, headers=headers)
        except httpx.TimeoutException as e:
            self._log(logging.WARNING, "Balance request timed out")
            raise ProviderError("Balance request timed out") from e
        except httpx.HTTPError as e:
            self._log(logging.WARNING, "Balance request HTTP error: %s", e)
            raise ProviderError(f"Balance request failed: {e}") from e

        if response.status_code == 401:
            self._log(logging.INFO, "Access token expired (401)")
            return None

        if response.status_code != 200:
            self._log(logging.ERROR, "Unexpected HTTP %s during balance fetch", response.status_code)
            raise ProviderError(f"Unexpected response during balance fetch: HTTP {response.status_code}")

        data = response.json()

        if data.get("code") != 0:
            msg = data.get("message", "Balance fetch failed")
            self._log(logging.WARNING, "Balance fetch failed: %s", msg)
            raise ProviderError(f"Balance fetch failed: {msg}")

        balance = data.get("data", {}).get("balance")

        # Parse balance: float, numeric string, or error
        if balance is None:
            self._log(logging.ERROR, "Balance field missing in response")
            raise ProviderError("Balance field missing in response")

        if isinstance(balance, (int, float)):
            return float(balance)

        if isinstance(balance, str):
            # Try numeric string
            try:
                return float(balance)
            except ValueError as e:
                self._log(logging.ERROR, "Balance is non-numeric string: %s", balance)
                raise ProviderError(f"Balance is not a valid number: {balance}") from e

        self._log(logging.ERROR, "Balance has unexpected type: %s", type(balance).__name__)
        raise ProviderError(f"Balance has unexpected type: {type(balance).__name__}")
