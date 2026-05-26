"""Comprehensive tests for NewApiClient."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
import respx
from httpx import Response

# Ensure src is on path for imports
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
from quota_bot.providers.errors import ProviderError, Unsupported2FAError
from quota_bot.providers.new_api import NewApiClient

BASE_URL = "http://localhost:3001"
USERNAME = "testuser"
PASSWORD = "testpassword"


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------


def make_success_response(data: dict[str, Any], message: str | None = None) -> dict[str, Any]:
    """Create a standard success response."""
    resp: dict[str, Any] = {"success": True}
    if message is not None:
        resp["message"] = message
    resp["data"] = data
    return resp


def make_error_response(message: str) -> dict[str, Any]:
    """Create a standard error response."""
    return {"success": False, "message": message}


# ---------------------------------------------------------------------------
# Test 1: happy_path_login_and_balance
# ---------------------------------------------------------------------------


class TestHappyPathLoginAndBalance:
    """Test login succeeds and balance is returned as integer."""

    @pytest.mark.asyncio
    async def test_happy_path_login_and_balance(self) -> None:
        """Verify login request is sent and raw quota is returned as integer."""
        with respx.mock(assert_all_called=False) as respx_mock:
            # Mock login
            login_route = respx_mock.post(f"{BASE_URL}/api/user/login").mock(
                return_value=Response(
                    200,
                    json=make_success_response({"token": "lm_fake123"}),
                )
            )
            # Mock balance
            balance_route = respx_mock.get(f"{BASE_URL}/api/user/self").mock(
                return_value=Response(
                    200,
                    json=make_success_response({"quota": 250000}),
                )
            )

            client = NewApiClient(BASE_URL, USERNAME, PASSWORD)
            try:
                await client.login()
                balance = await client.get_balance()

                assert balance == 250000
                assert login_route.called
                assert balance_route.called
            finally:
                await client.close()


# ---------------------------------------------------------------------------
# Test 2: quota_string_normalization
# ---------------------------------------------------------------------------


class TestQuotaStringNormalization:
    """Test that string quota is normalized to int."""

    @pytest.mark.asyncio
    async def test_quota_string_normalization(self) -> None:
        """Verify base-10 integer string quota is normalized to int."""
        with respx.mock(assert_all_called=False) as respx_mock:
            # Mock balance returning string quota
            respx_mock.get(f"{BASE_URL}/api/user/self").mock(
                return_value=Response(
                    200,
                    json=make_success_response({"quota": "500000"}),
                )
            )

            client = NewApiClient(BASE_URL, USERNAME, PASSWORD, access_token="fake_token")
            try:
                balance = await client.get_balance()
                assert balance == 500000
                assert isinstance(balance, int)
            finally:
                await client.close()


# ---------------------------------------------------------------------------
# Test 3: non_integer_quota_rejected
# ---------------------------------------------------------------------------


class TestNonIntegerQuotaRejected:
    """Test that non-integer quota values are rejected."""

    @pytest.mark.asyncio
    async def test_float_quota_rejected(self) -> None:
        """Verify float quota raises ProviderError."""
        with respx.mock(assert_all_called=False) as respx_mock:
            respx_mock.get(f"{BASE_URL}/api/user/self").mock(
                return_value=Response(
                    200,
                    json=make_success_response({"quota": 12.5}),
                )
            )

            client = NewApiClient(BASE_URL, USERNAME, PASSWORD, access_token="fake_token")
            try:
                with pytest.raises(ProviderError, match="invalid type"):
                    await client.get_balance()
            finally:
                await client.close()

    @pytest.mark.asyncio
    async def test_non_integer_string_quota_rejected(self) -> None:
        """Verify non-integer string quota raises ProviderError."""
        with respx.mock(assert_all_called=False) as respx_mock:
            respx_mock.get(f"{BASE_URL}/api/user/self").mock(
                return_value=Response(
                    200,
                    json=make_success_response({"quota": "12.5"}),
                )
            )

            client = NewApiClient(BASE_URL, USERNAME, PASSWORD, access_token="fake_token")
            try:
                with pytest.raises(ProviderError, match="not a valid integer string"):
                    await client.get_balance()
            finally:
                await client.close()

    @pytest.mark.asyncio
    async def test_null_quota_rejected(self) -> None:
        """Verify null quota raises ProviderError."""
        with respx.mock(assert_all_called=False) as respx_mock:
            respx_mock.get(f"{BASE_URL}/api/user/self").mock(
                return_value=Response(
                    200,
                    json=make_success_response({"quota": None}),
                )
            )

            client = NewApiClient(BASE_URL, USERNAME, PASSWORD, access_token="fake_token")
            try:
                with pytest.raises(ProviderError, match="quota is missing"):
                    await client.get_balance()
            finally:
                await client.close()


# ---------------------------------------------------------------------------
# Test 4: success_false_raises_sanitized_error
# ---------------------------------------------------------------------------


class TestSuccessFalseRaisesSanitizedError:
    """Test that success:false responses raise sanitized errors."""

    @pytest.mark.asyncio
    async def test_login_success_false_sanitized(self) -> None:
        """Verify login failure raises sanitized error without password/token."""
        with respx.mock(assert_all_called=False) as respx_mock:
            respx_mock.post(f"{BASE_URL}/api/user/login").mock(
                return_value=Response(
                    200,
                    json=make_error_response("用户名或密码错误"),
                )
            )

            client = NewApiClient(BASE_URL, USERNAME, PASSWORD)
            try:
                with pytest.raises(ProviderError) as exc_info:
                    await client.login()
                error_msg = str(exc_info.value)
                # Must contain provider identity for debugging
                assert "localhost:3001" in error_msg or "new-api" in error_msg
                # Must NOT contain password or token
                assert PASSWORD not in error_msg
                assert "fake123" not in error_msg
            finally:
                await client.close()

    @pytest.mark.asyncio
    async def test_balance_success_false_sanitized(self) -> None:
        """Verify balance fetch failure raises sanitized error without sensitive data."""
        with respx.mock(assert_all_called=False) as respx_mock:
            respx_mock.get(f"{BASE_URL}/api/user/self").mock(
                return_value=Response(
                    200,
                    json=make_error_response("Invalid token"),
                )
            )

            client = NewApiClient(BASE_URL, USERNAME, PASSWORD, access_token="secret_token")
            try:
                with pytest.raises(ProviderError) as exc_info:
                    await client.get_balance()
                error_msg = str(exc_info.value)
                # Must contain provider identity for debugging
                assert "localhost:3001" in error_msg or "new-api" in error_msg
                # Must NOT contain access token
                assert "secret_token" not in error_msg
            finally:
                await client.close()


# ---------------------------------------------------------------------------
# Test 5: missing_quota_raises_provider_error
# ---------------------------------------------------------------------------


class TestMissingQuotaRaisesProviderError:
    """Test that missing quota field raises ProviderError."""

    @pytest.mark.asyncio
    async def test_missing_quota_raises_provider_error(self) -> None:
        """Verify missing quota field raises ProviderError."""
        with respx.mock(assert_all_called=False) as respx_mock:
            respx_mock.get(f"{BASE_URL}/api/user/self").mock(
                return_value=Response(
                    200,
                    json=make_success_response({}),  # no quota field
                )
            )

            client = NewApiClient(BASE_URL, USERNAME, PASSWORD, access_token="fake_token")
            try:
                with pytest.raises(ProviderError, match="quota is missing"):
                    await client.get_balance()
            finally:
                await client.close()


# ---------------------------------------------------------------------------
# Test 6: 401_triggers_relogin_retry
# ---------------------------------------------------------------------------


class Test401TriggersReloginRetry:
    """Test that 401 triggers one relogin then retry."""

    @pytest.mark.asyncio
    async def test_401_triggers_relogin_retry(self) -> None:
        """Verify 401 triggers exactly one relogin attempt then retry succeeds."""
        with respx.mock(assert_all_called=False) as respx_mock:
            call_count = {"login": 0, "balance": 0}

            def balance_response(request: Any) -> Response:
                call_count["balance"] += 1
                if call_count["balance"] == 1:
                    # First call returns 401
                    return Response(401, json=make_error_response("Unauthorized"))
                # Second call succeeds
                return Response(200, json=make_success_response({"quota": 750000}))

            def login_response(request: Any) -> Response:
                call_count["login"] += 1
                return Response(200, json=make_success_response({"token": "lm_new_token"}))

            respx_mock.post(f"{BASE_URL}/api/user/login").mock(side_effect=login_response)
            respx_mock.get(f"{BASE_URL}/api/user/self").mock(side_effect=balance_response)

            client = NewApiClient(BASE_URL, USERNAME, PASSWORD)
            try:
                balance = await client.get_balance()

                assert balance == 750000
                # Exactly one relogin attempt
                assert call_count["login"] == 1
                # Two balance attempts (first 401, then retry)
                assert call_count["balance"] == 2
            finally:
                await client.close()


# ---------------------------------------------------------------------------
# Test 7: access_token_bypasses_login
# ---------------------------------------------------------------------------


class TestAccessTokenBypassesLogin:
    """Test that access_token bypasses login."""

    @pytest.mark.asyncio
    async def test_access_token_bypasses_login(self) -> None:
        """Verify no login POST is sent when access_token is provided."""
        with respx.mock(assert_all_called=False) as respx_mock:
            login_route = respx_mock.post(f"{BASE_URL}/api/user/login").mock(
                return_value=Response(
                    200,
                    json=make_success_response({"token": "lm_should_not_be_called"}),
                )
            )
            respx_mock.get(f"{BASE_URL}/api/user/self").mock(
                return_value=Response(
                    200,
                    json=make_success_response({"quota": 300000}),
                )
            )

            client = NewApiClient(
                BASE_URL,
                USERNAME,
                PASSWORD,
                access_token="my_access_token",
            )
            try:
                balance = await client.get_balance()

                assert balance == 300000
                # Login should NOT have been called
                assert not login_route.called
            finally:
                await client.close()


# ---------------------------------------------------------------------------
# Test 8: 2fa_unsupported
# ---------------------------------------------------------------------------


class Test2FAUnsupported:
    """Test that 2FA requirement raises Unsupported2FAError."""

    @pytest.mark.asyncio
    async def test_2fa_unsupported(self) -> None:
        """Verify 2FA requirement raises Unsupported2FAError with message."""
        with respx.mock(assert_all_called=False) as respx_mock:
            respx_mock.post(f"{BASE_URL}/api/user/login").mock(
                return_value=Response(
                    200,
                    json={"success": True, "data": {"require_2fa": True}},
                )
            )

            client = NewApiClient(BASE_URL, USERNAME, PASSWORD)
            try:
                with pytest.raises(Unsupported2FAError, match="2FA is required"):
                    await client.login()
            finally:
                await client.close()


# ---------------------------------------------------------------------------
# Test 9: display_balance_conversion
# ---------------------------------------------------------------------------


class TestDisplayBalanceConversion:
    """Test display balance conversion uses quota_per_unit."""

    @pytest.mark.asyncio
    async def test_display_balance_conversion(self) -> None:
        """Verify get_display_balance returns correct USD conversion."""
        with respx.mock(assert_all_called=False) as respx_mock:
            respx_mock.get(f"{BASE_URL}/api/status").mock(
                return_value=Response(
                    200,
                    json={
                        "system_status": {
                            "quota_per_unit": 500_000,
                        }
                    },
                )
            )

            client = NewApiClient(BASE_URL, USERNAME, PASSWORD, access_token="fake_token")
            try:
                # Fetch status to set quota_per_unit
                await client.fetch_status()

                # get_display_balance(250000) should return 0.5
                display = await client.get_display_balance(250000)
                assert display == 0.5
            finally:
                await client.close()

    @pytest.mark.asyncio
    async def test_display_balance_default_quota_per_unit(self) -> None:
        """Verify get_display_balance uses default quota_per_unit if not fetched."""
        client = NewApiClient(BASE_URL, USERNAME, PASSWORD, access_token="fake_token")
        try:
            # get_display_balance(250000) should return 0.5 with default 500000
            display = await client.get_display_balance(250000)
            assert display == 0.5
        finally:
            await client.close()


# ---------------------------------------------------------------------------
# Test 10: fetch_status
# ---------------------------------------------------------------------------


class TestFetchStatus:
    """Test fetch_status method."""

    @pytest.mark.asyncio
    async def test_fetch_status_success(self) -> None:
        """Verify fetch_status returns quota_per_unit from API."""
        with respx.mock(assert_all_called=False) as respx_mock:
            respx_mock.get(f"{BASE_URL}/api/status").mock(
                return_value=Response(
                    200,
                    json={
                        "system_status": {
                            "quota_per_unit": 400_000,
                        }
                    },
                )
            )

            client = NewApiClient(BASE_URL, USERNAME, PASSWORD)
            try:
                quota_per_unit = await client.fetch_status()
                assert quota_per_unit == 400_000
            finally:
                await client.close()

    @pytest.mark.asyncio
    async def test_fetch_status_default_on_missing(self) -> None:
        """Verify fetch_status returns default when quota_per_unit missing."""
        with respx.mock(assert_all_called=False) as respx_mock:
            respx_mock.get(f"{BASE_URL}/api/status").mock(
                return_value=Response(
                    200,
                    json={"system_status": {}},
                )
            )

            client = NewApiClient(BASE_URL, USERNAME, PASSWORD)
            try:
                quota_per_unit = await client.fetch_status()
                assert quota_per_unit == 500_000  # DEFAULT_QUOTA_PER_UNIT
            finally:
                await client.close()


# ---------------------------------------------------------------------------
# Test 11: error_message_sanitization
# ---------------------------------------------------------------------------


class TestErrorMessageSanitization:
    """Test that error messages don't leak secrets."""

    @pytest.mark.asyncio
    async def test_long_error_message_truncated(self) -> None:
        """Verify long error messages are truncated to prevent log flooding."""
        long_message = "x" * 500
        with respx.mock(assert_all_called=False) as respx_mock:
            respx_mock.post(f"{BASE_URL}/api/user/login").mock(
                return_value=Response(
                    200,
                    json=make_error_response(long_message),
                )
            )

            client = NewApiClient(BASE_URL, USERNAME, PASSWORD)
            try:
                with pytest.raises(ProviderError) as exc_info:
                    await client.login()
                error_msg = str(exc_info.value)
                # Message should be truncated
                assert len(error_msg) <= 250
            finally:
                await client.close()


# ---------------------------------------------------------------------------
# Test 12: token_refresh_on_expiry
# ---------------------------------------------------------------------------


class TestTokenRefreshOnExpiry:
    """Test that expired token triggers re-login and retry."""

    @pytest.mark.asyncio
    async def test_401_triggers_relogin_and_retries_with_new_token(self) -> None:
        """Verify 401 triggers relogin, gets new token, retries and succeeds."""
        with respx.mock(assert_all_called=False) as respx_mock:
            call_count = {"login": 0, "balance": 0}

            def login_response(request: Any) -> Response:
                call_count["login"] += 1
                tokens = ["lm_token_v1", "lm_token_v2", "lm_token_v3"]
                return Response(
                    200,
                    json=make_success_response({"token": tokens[min(call_count["login"] - 1, 2)]}),
                )

            def balance_response(request: Any) -> Response:
                call_count["balance"] += 1
                if call_count["balance"] == 1:
                    # First call returns 401
                    return Response(401, json=make_error_response("Unauthorized"))
                # Subsequent calls succeed
                return Response(200, json=make_success_response({"quota": 850000}))

            respx_mock.post(f"{BASE_URL}/api/user/login").mock(side_effect=login_response)
            respx_mock.get(f"{BASE_URL}/api/user/self").mock(side_effect=balance_response)

            client = NewApiClient(BASE_URL, USERNAME, PASSWORD)
            try:
                balance = await client.get_balance()

                assert balance == 850000
                assert call_count["login"] == 1
                assert call_count["balance"] == 2
                assert client._session_token is not None
            finally:
                await client.close()


# ---------------------------------------------------------------------------
# Test 13: get_display_balance_zero_quota
# ---------------------------------------------------------------------------


class TestDisplayBalanceZeroQuota:
    """Test display balance conversion with zero quota."""

    @pytest.mark.asyncio
    async def test_zero_quota_displays_as_zero_usd(self) -> None:
        """Verify zero quota displays as $0.00 USD."""
        client = NewApiClient(BASE_URL, USERNAME, PASSWORD, access_token="fake_token")
        try:
            # get_display_balance(0) should return 0.0
            display = await client.get_display_balance(0)
            assert display == 0.0
        finally:
            await client.close()


# ---------------------------------------------------------------------------
# Test 14: concurrent_login_prevention
# ---------------------------------------------------------------------------


class TestConcurrentLoginPrevention:
    """Test that concurrent login requests don't cause multiple login calls."""

    @pytest.mark.asyncio
    async def test_concurrent_login_only_calls_login_once(self) -> None:
        """Verify two simultaneous login requests only result in one login call."""
        with respx.mock(assert_all_called=False) as respx_mock:
            call_count = {"login": 0}

            def login_response(request: Any) -> Response:
                call_count["login"] += 1
                return Response(
                    200,
                    json=make_success_response({"token": f"lm_token_{call_count['login']}"}),
                )

            respx_mock.post(f"{BASE_URL}/api/user/login").mock(side_effect=login_response)
            respx_mock.get(f"{BASE_URL}/api/user/self").mock(
                return_value=Response(200, json=make_success_response({"quota": 500000}))
            )

            client = NewApiClient(BASE_URL, USERNAME, PASSWORD)

            import asyncio

            try:
                # Fire two concurrent login+balance requests
                async def login_and_balance():
                    await client.login()
                    return await client.get_balance()

                results = await asyncio.gather(login_and_balance(), login_and_balance())

                # Both should succeed
                assert results[0] == 500000
                assert results[1] == 500000

                # Login should only be called once (second request waits for first)
                assert call_count["login"] == 1
            finally:
                await client.close()


# ---------------------------------------------------------------------------
# Test 15: no_secrets_in_logs
# ---------------------------------------------------------------------------


class TestNoSecretsInLogs:
    """Test that error messages don't leak passwords or tokens to logs."""

    @pytest.mark.asyncio
    async def test_login_error_does_not_leak_password(self) -> None:
        """Verify login failure doesn't include password in exception message."""
        with respx.mock(assert_all_called=False) as respx_mock:
            # Server returns error that mentions the wrong password
            respx_mock.post(f"{BASE_URL}/api/user/login").mock(
                return_value=Response(
                    200,
                    json=make_error_response(f"Invalid credentials for user {USERNAME}"),
                )
            )

            client = NewApiClient(BASE_URL, USERNAME, PASSWORD)
            try:
                with pytest.raises(ProviderError) as exc_info:
                    await client.login()
                error_msg = str(exc_info.value)
                # Password must not appear in error message
                assert PASSWORD not in error_msg
            finally:
                await client.close()

    @pytest.mark.asyncio
    async def test_error_message_from_server_is_sanitized(self) -> None:
        """Verify error messages from server are truncated but identity preserved."""
        long_error = "Server error: something went wrong with request xyz123"
        with respx.mock(assert_all_called=False) as respx_mock:
            respx_mock.post(f"{BASE_URL}/api/user/login").mock(
                return_value=Response(200, json=make_error_response(long_error))
            )

            client = NewApiClient(BASE_URL, USERNAME, PASSWORD)
            try:
                with pytest.raises(ProviderError) as exc_info:
                    await client.login()
                error_msg = str(exc_info.value)
                # Should contain identity key for debugging
                assert "localhost:3001" in error_msg or "new-api" in error_msg
                # Should be truncated
                assert len(error_msg) <= 250
            finally:
                await client.close()
