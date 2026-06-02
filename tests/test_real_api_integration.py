"""Real-world API integration tests for quota-bot providers.

Tests actual connectivity, login, balance fetching against real API endpoints.
Requires env vars and a valid /tmp/real_api_config.json.
"""

from __future__ import annotations

import logging
import os
import sys

import pytest

from quota_bot.providers.new_api import NewApiClient
from quota_bot.providers.sub2api import Sub2ApiClient

logging.basicConfig(level=logging.INFO, stream=sys.stderr)
logger = logging.getLogger(__name__)

# ── Real endpoint credentials from user ──────────────────────────────────────

REAL_ACCOUNTS = [
    # sub2api endpoints
    {
        "name": "mdkj.lol",
        "provider_type": "sub2api",
        "base_url": "https://mdkj.lol",
        "email": "zenkethu@gmail.com",
        "password_env": "SUB2API_MDKJ_PASSWORD",
        "expected_min_balance": 0.0,
    },
    {
        "name": "xixiapi.cc",
        "provider_type": "sub2api",
        "base_url": "https://xixiapi.cc",
        "email": "xixigpt@zenkexi.com",
        "password_env": "SUB2API_XIXIAPI_PASSWORD",
        "expected_min_balance": 0.0,
    },
    # new-api endpoint (old one-api fork — needs new-api-user header)
    {
        "name": "zzshu.cc",
        "provider_type": "new-api",
        "base_url": "https://zzshu.cc",
        "username": "zenkexi",
        "password_env": "NEWAPI_ZZSHU_PASSWORD",
    },
]

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("SUB2API_MDKJ_PASSWORD"),
        reason="SUB2API_MDKJ_PASSWORD not set",
    ),
    pytest.mark.skipif(
        not os.environ.get("SUB2API_XIXIAPI_PASSWORD"),
        reason="SUB2API_XIXIAPI_PASSWORD not set",
    ),
]


# ── Sub2Api Real API Tests ───────────────────────────────────────────────────


class TestSub2ApiRealEndpoints:
    """Real-world sub2api endpoint integration tests."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "account",
        [a for a in REAL_ACCOUNTS if a["provider_type"] == "sub2api"],
        ids=lambda a: a["name"],
    )
    async def test_sub2api_login_and_balance(self, account: dict) -> None:
        """Test real sub2api login and balance fetch."""
        password = os.environ.get(account["password_env"])
        assert password, f"Password env var {account['password_env']} not set"

        client = Sub2ApiClient(
            base_url=account["base_url"],
            email=account["email"],
            password=password,
            instance_name=account["name"],
        )

        try:
            await client.login()
            assert client._access_token is not None, "access_token must be set after login"
            assert client._refresh_token is not None, "refresh_token must be set after login"

            balance = await client.get_balance()
            logger.info("OK %s balance: $%.4f USD", account["name"], balance)

            assert isinstance(balance, float), "balance must be float"
            assert balance >= account["expected_min_balance"], (
                f"balance ${balance:.4f} < expected min ${account['expected_min_balance']:.4f}"
            )
        finally:
            await client.close()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "account",
        [a for a in REAL_ACCOUNTS if a["provider_type"] == "sub2api"],
        ids=lambda a: a["name"],
    )
    async def test_sub2api_balance_consistency(self, account: dict) -> None:
        """Test balance fetch is consistent across multiple calls."""
        password = os.environ.get(account["password_env"])
        assert password

        client = Sub2ApiClient(
            base_url=account["base_url"],
            email=account["email"],
            password=password,
            instance_name=account["name"],
        )

        try:
            await client.login()
            b1 = await client.get_balance()
            b2 = await client.get_balance()
            # Balance should not change drastically between two calls
            assert abs(b1 - b2) < 1.0, (
                f"Balance changed by ${abs(b1 - b2):.4f} between consecutive calls"
            )
            logger.info("OK %s balance consistent: $%.4f -> $%.4f", account["name"], b1, b2)
        finally:
            await client.close()


# ── NewApi Real API Tests ────────────────────────────────────────────────────


class TestNewApiRealEndpoint:
    """Real-world new-api endpoint integration test.

    zzshu.cc runs an old one-api fork that requires:
      1. Session cookie from login (stored by httpx)
      2. new-api-user header with user data.id
    The fixed NewApiClient extracts data.id from login and sends it.
    """

    @pytest.mark.asyncio
    async def test_newapi_old_format_login_and_balance(self) -> None:
        """Old format: login + new-api-user header + cookie = balance works."""
        account = [a for a in REAL_ACCOUNTS if a["provider_type"] == "new-api"][0]
        password = os.environ.get(account["password_env"])
        if not password:
            pytest.skip(f"{account['password_env']} not set")

        client = NewApiClient(
            base_url=account["base_url"],
            username=account["username"],
            password=password,
        )

        try:
            await client.login()
            # Old format: cookie auth + user_id from data.id
            assert client._cookie_auth is True, "Expected cookie-based auth"
            assert client._session_token is None, "No lm_ token for old format"
            assert client._user_id is not None, "User ID must be extracted from login"
            logger.info("  user_id=%d", client._user_id)

            # Balance should now work with new-api-user header + cookie
            balance = await client.get_balance()
            logger.info(
                "OK %s balance: raw quota=%d (user_id=%d)",
                account["name"], balance, client._user_id,
            )

            assert isinstance(balance, int), "balance must be int (raw quota)"
            assert balance >= 0, f"balance {balance} must be >= 0"
        finally:
            await client.close()

    @pytest.mark.asyncio
    async def test_newapi_with_access_token(self) -> None:
        """Test with an explicitly provided access_token."""
        access_token = os.environ.get("NEWAPI_ZZSHU_ACCESS_TOKEN")
        if not access_token:
            pytest.skip("NEWAPI_ZZSHU_ACCESS_TOKEN not set")

        account = [a for a in REAL_ACCOUNTS if a["provider_type"] == "new-api"][0]

        client = NewApiClient(
            base_url=account["base_url"],
            username=account["username"],
            password="irrelevant",
            access_token=access_token,
        )

        try:
            await client.login()
            assert client._session_token is None, "No session token needed"
            balance = await client.get_balance()
            logger.info("OK %s balance with access_token: raw quota=%d", account["name"], balance)
            assert isinstance(balance, int)
            assert balance >= 0
        finally:
            await client.close()


# ── Integration: Full Monitor Cycle ─────────────────────────────────────────


class TestFullMonitorCycle:
    """Run a complete monitor check cycle against real endpoints."""

    @pytest.mark.asyncio
    async def test_full_monitor_check(self) -> None:
        """Create monitor from config, check all accounts in parallel."""
        from quota_bot.config import load_config
        from quota_bot.monitor import Monitor

        config = load_config("/tmp/real_api_config.json")

        monitor = Monitor(config=config)

        events = await monitor.check_all()
        logger.info("OK Full monitor check completed. Events: %d", len(events))

        assert isinstance(events, list), "check_all must return a list"

        # Sub2api + new-api should all succeed — no low crossing alerts
        low_events = [e for e in events if e.event_type == "low_crossing"]
        assert len(low_events) == 0, (
            f"Expected 0 low crossing events: {low_events}"
        )

        # Print all events for visibility
        for event in events:
            logger.info("  Event: %s | %s | %s", event.event_type, event.identity_key, event.message)

        await monitor.close()
