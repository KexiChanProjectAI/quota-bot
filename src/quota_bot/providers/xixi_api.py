"""XixiApiClient implementation for xixi-api provider (bare API key, no login)."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from quota_bot.providers.errors import ProviderError

ENDPOINTS: list[str] = [
    "/v1/usage",
    "/v1/user/balance",
    "/user/balance",
    "/dashboard/billing/credit_grants",
    "/v1/dashboard/billing/credit_grants",
    "/api/user/self",
]
DEFAULT_UNIT = "USD"
TIMEOUT_SECONDS = 10.0

logger = logging.getLogger(__name__)


def _normalize_balance(value: Any) -> float | None:
    """Normalize a balance value to float.

    Returns None for booleans, unsupported types, and non-numeric strings.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


class XixiApiClient:
    """Async client for xixi-api provider (bare API key balance checks)."""

    def __init__(self, base_url: str, api_key: str, instance_name: str = "default"):
        """Initialize the client.

        Args:
            base_url: API base URL (e.g. "https://xixiapi.cc").
            api_key: Account API key (stored, NEVER logged).
            instance_name: Instance name for logging identity.
        """
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key  # stored for request auth, NEVER logged
        self._instance_name = instance_name
        self._client: httpx.AsyncClient | None = None
        self._last_unit: str = DEFAULT_UNIT

    def _identity_key(self, account_name: str | None = None) -> str:
        """Return provider identity key for logging (no secrets)."""
        if account_name is None:
            return f"xixi-api:{self._instance_name}"
        return f"xixi-api:{self._instance_name}:{account_name}"

    def get_last_unit(self) -> str:
        """Return the unit reported by the last successful balance fetch.

        Defaults to "USD" if no successful fetch has happened yet.
        """
        return self._last_unit

    async def _ensure_client(self) -> httpx.AsyncClient:
        """Ensure HTTP client is initialized."""
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(TIMEOUT_SECONDS))
        return self._client

    async def close(self) -> None:
        """Close the HTTP client."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def login(self, force: bool = False) -> None:
        """No-op: bare API key requires no login.

        Exists because Monitor.check_account() unconditionally calls
        await client.login() before get_balance().
        """
        return None

    def _build_headers(self) -> dict[str, str]:
        """Build request headers for bare API key auth."""
        return {
            "Authorization": f"Bearer {self._api_key}",
            "X-API-Key": self._api_key,
            "Accept": "application/json",
        }

    async def get_balance(self) -> float:
        """Iterate ENDPOINTS in order; first one with HTTP 200 + JSON 'balance' wins.

        Raises ProviderError on exhaustion. Error messages are sanitized
        (no API key, no response bodies).
        """
        client = await self._ensure_client()
        identity = self._identity_key()
        headers = self._build_headers()

        for endpoint in ENDPOINTS:
            url = f"{self.base_url}{endpoint}"
            try:
                response = await client.get(url, headers=headers)
            except httpx.RequestError as e:
                logger.debug("%s: request to %s failed: %s", identity, endpoint, e)
                continue

            if response.status_code != 200:
                continue

            try:
                data = response.json()
            except (ValueError, httpx.HTTPError) as e:
                logger.debug("%s: %s returned invalid JSON: %s", identity, endpoint, e)
                continue

            if not isinstance(data, dict):
                continue

            balance_raw = data.get("balance")
            if balance_raw is None:
                continue

            normalized = _normalize_balance(balance_raw)
            if normalized is None:
                logger.debug(
                    "%s: %s returned 'balance' of unexpected type %s",
                    identity,
                    endpoint,
                    type(balance_raw).__name__,
                )
                continue

            self._last_unit = str(data.get("unit") or DEFAULT_UNIT)
            logger.info(
                "%s: fetched balance=%s unit=%s via %s",
                identity,
                normalized,
                self._last_unit,
                endpoint,
            )
            return normalized

        raise ProviderError(f"{identity}: no endpoint returned a valid 'balance' field")
