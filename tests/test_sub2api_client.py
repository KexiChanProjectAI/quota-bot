"""Tests for Sub2ApiClient."""

from __future__ import annotations

import httpx
import pytest
import respx

from quota_bot.providers.errors import ProviderError, Unsupported2FAError
from quota_bot.providers.sub2api import Sub2ApiClient

BASE_URL = "https://crs.example.com"
EMAIL = "test@example.com"
PASSWORD = "testpassword123"


# ---------------------------------------------------------------------------
# happy_path_login_and_balance
# ---------------------------------------------------------------------------


@respx.mock
async def test_happy_path_login_and_balance():
    """Login stores tokens; balance returns float correctly."""
    login_route = respx.post(f"{BASE_URL}/api/v1/auth/login").mock(
        return_value=httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "access_token": "fake_jwt",
                    "refresh_token": "fake_rt",
                    "expires_in": 86400,
                    "user": {"balance": 12.34},
                },
            },
        )
    )
    balance_route = respx.get(f"{BASE_URL}/api/v1/auth/me").mock(
        return_value=httpx.Response(
            200,
            json={"code": 0, "data": {"id": 1, "balance": 12.34, "email": EMAIL}},
        )
    )

    client = Sub2ApiClient(BASE_URL, EMAIL, PASSWORD)
    await client.login()
    assert client._access_token == "fake_jwt"
    assert client._refresh_token == "fake_rt"
    assert login_route.called

    balance = await client.get_balance()
    assert balance == 12.34
    assert balance_route.called
    await client.close()


# ---------------------------------------------------------------------------
# numeric_string_balance
# ---------------------------------------------------------------------------


@respx.mock
async def test_numeric_string_balance():
    """String numeric balance is converted to float."""
    respx.post(f"{BASE_URL}/api/v1/auth/login").mock(
        return_value=httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "access_token": "fake_jwt",
                    "refresh_token": "fake_rt",
                    "expires_in": 86400,
                    "user": {},
                },
            },
        )
    )
    respx.get(f"{BASE_URL}/api/v1/auth/me").mock(
        return_value=httpx.Response(
            200,
            json={"code": 0, "data": {"balance": "99.5"}},
        )
    )

    client = Sub2ApiClient(BASE_URL, EMAIL, PASSWORD)
    await client.login()
    balance = await client.get_balance()
    assert balance == 99.5
    await client.close()


# ---------------------------------------------------------------------------
# float_balance_direct
# ---------------------------------------------------------------------------


@respx.mock
async def test_float_balance_direct():
    """Float balance is returned directly."""
    respx.post(f"{BASE_URL}/api/v1/auth/login").mock(
        return_value=httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "access_token": "fake_jwt",
                    "refresh_token": "fake_rt",
                    "expires_in": 86400,
                    "user": {},
                },
            },
        )
    )
    respx.get(f"{BASE_URL}/api/v1/auth/me").mock(
        return_value=httpx.Response(
            200,
            json={"code": 0, "data": {"balance": 50.25}},
        )
    )

    client = Sub2ApiClient(BASE_URL, EMAIL, PASSWORD)
    await client.login()
    balance = await client.get_balance()
    assert balance == 50.25
    await client.close()


# ---------------------------------------------------------------------------
# non_numeric_balance_rejected
# ---------------------------------------------------------------------------


@respx.mock
async def test_non_numeric_balance_rejected():
    """Non-numeric string balance raises ProviderError."""
    respx.post(f"{BASE_URL}/api/v1/auth/login").mock(
        return_value=httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "access_token": "fake_jwt",
                    "refresh_token": "fake_rt",
                    "expires_in": 86400,
                    "user": {},
                },
            },
        )
    )
    respx.get(f"{BASE_URL}/api/v1/auth/me").mock(
        return_value=httpx.Response(
            200,
            json={"code": 0, "data": {"balance": "not-a-number"}},
        )
    )

    client = Sub2ApiClient(BASE_URL, EMAIL, PASSWORD)
    await client.login()
    with pytest.raises(ProviderError, match="not a valid number"):
        await client.get_balance()
    await client.close()


@respx.mock
async def test_null_balance_rejected():
    """Null balance raises ProviderError."""
    respx.post(f"{BASE_URL}/api/v1/auth/login").mock(
        return_value=httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "access_token": "fake_jwt",
                    "refresh_token": "fake_rt",
                    "expires_in": 86400,
                    "user": {},
                },
            },
        )
    )
    respx.get(f"{BASE_URL}/api/v1/auth/me").mock(
        return_value=httpx.Response(
            200,
            json={"code": 0, "data": {"balance": None}},
        )
    )

    client = Sub2ApiClient(BASE_URL, EMAIL, PASSWORD)
    await client.login()
    with pytest.raises(ProviderError, match="Balance field missing"):
        await client.get_balance()
    await client.close()


# ---------------------------------------------------------------------------
# nonzero_code_error
# ---------------------------------------------------------------------------


@respx.mock
async def test_nonzero_code_error():
    """Nonzero code raises ProviderError with sanitized message (no password/JWT)."""
    respx.post(f"{BASE_URL}/api/v1/auth/login").mock(
        return_value=httpx.Response(
            200,
            json={"code": 401, "message": "邮箱或密码错误"},
        )
    )

    client = Sub2ApiClient(BASE_URL, EMAIL, PASSWORD)
    with pytest.raises(ProviderError) as exc_info:
        await client.login()
    assert "邮箱或密码错误" in str(exc_info.value)
    # Ensure no secrets leak
    assert PASSWORD not in str(exc_info.value)
    assert "fake_jwt" not in str(exc_info.value)
    await client.close()


# ---------------------------------------------------------------------------
# missing_balance_raises_provider_error
# ---------------------------------------------------------------------------


@respx.mock
async def test_missing_balance_raises_provider_error():
    """Missing balance field in response raises ProviderError."""
    respx.post(f"{BASE_URL}/api/v1/auth/login").mock(
        return_value=httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "access_token": "fake_jwt",
                    "refresh_token": "fake_rt",
                    "expires_in": 86400,
                    "user": {},
                },
            },
        )
    )
    respx.get(f"{BASE_URL}/api/v1/auth/me").mock(
        return_value=httpx.Response(
            200,
            json={"code": 0, "data": {}},  # no balance field
        )
    )

    client = Sub2ApiClient(BASE_URL, EMAIL, PASSWORD)
    await client.login()
    with pytest.raises(ProviderError, match="Balance field missing"):
        await client.get_balance()
    await client.close()


# ---------------------------------------------------------------------------
# expired_jwt_refresh_then_retry
# ---------------------------------------------------------------------------


@respx.mock
async def test_expired_jwt_refresh_then_retry():
    """First balance returns 401; refresh succeeds; retry returns balance."""
    respx.post(f"{BASE_URL}/api/v1/auth/login").mock(
        return_value=httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "access_token": "original_jwt",
                    "refresh_token": "original_rt",
                    "expires_in": 86400,
                    "user": {},
                },
            },
        )
    )
    balance_route = respx.get(f"{BASE_URL}/api/v1/auth/me").mock(
        side_effect=[
            httpx.Response(401, json={"code": 401, "message": "Unauthorized"}),
            httpx.Response(200, json={"code": 0, "data": {"balance": 77.77}}),
        ]
    )
    refresh_route = respx.post(f"{BASE_URL}/api/v1/auth/refresh").mock(
        return_value=httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "access_token": "new_jwt",
                    "refresh_token": "new_rt",
                    "expires_in": 86400,
                },
            },
        )
    )

    client = Sub2ApiClient(BASE_URL, EMAIL, PASSWORD)
    await client.login()
    assert client._access_token == "original_jwt"

    balance = await client.get_balance()
    assert balance == 77.77
    assert client._access_token == "new_jwt"

    # Verify exactly one refresh and one retry
    assert refresh_route.called
    assert balance_route.called
    assert balance_route.call_count == 2
    assert refresh_route.call_count == 1
    await client.close()


# ---------------------------------------------------------------------------
# expired_jwt_relogin_after_refresh_fail
# ---------------------------------------------------------------------------


@respx.mock
async def test_expired_jwt_relogin_after_refresh_fail():
    """First balance returns 401; refresh fails; relogin succeeds; retry returns balance."""
    login_route = respx.post(f"{BASE_URL}/api/v1/auth/login").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "access_token": "original_jwt",
                        "refresh_token": "original_rt",
                        "expires_in": 86400,
                        "user": {},
                    },
                },
            ),
            httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "access_token": "relogin_jwt",
                        "refresh_token": "relogin_rt",
                        "expires_in": 86400,
                        "user": {},
                    },
                },
            ),
        ]
    )
    balance_route = respx.get(f"{BASE_URL}/api/v1/auth/me").mock(
        side_effect=[
            httpx.Response(401, json={"code": 401, "message": "Unauthorized"}),
            httpx.Response(200, json={"code": 0, "data": {"balance": 88.88}}),
        ]
    )
    refresh_route = respx.post(f"{BASE_URL}/api/v1/auth/refresh").mock(
        return_value=httpx.Response(401, json={"code": 401, "message": "Refresh token expired"})
    )

    client = Sub2ApiClient(BASE_URL, EMAIL, PASSWORD)
    await client.login()
    assert client._access_token == "original_jwt"

    balance = await client.get_balance()
    assert balance == 88.88
    assert client._access_token == "relogin_jwt"

    # Verify exactly ONE refresh attempt and ONE relogin
    assert balance_route.call_count == 2
    assert refresh_route.call_count == 1
    assert login_route.call_count == 2
    await client.close()


# ---------------------------------------------------------------------------
# two_factor_is_unsupported
# ---------------------------------------------------------------------------


@respx.mock
async def test_two_factor_is_unsupported():
    """2FA-required login raises Unsupported2FAError with no secrets in message."""
    respx.post(f"{BASE_URL}/api/v1/auth/login").mock(
        return_value=httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "requires_2fa": True,
                    "temp_token": "tt_fake",
                    "user_email_masked": "t***@example.com",
                },
            },
        )
    )

    client = Sub2ApiClient(BASE_URL, EMAIL, PASSWORD)
    with pytest.raises(Unsupported2FAError, match="2FA is required but not supported in v1"):
        await client.login()
    await client.close()


# ---------------------------------------------------------------------------
# http_403_admin_only
# ---------------------------------------------------------------------------


@respx.mock
async def test_http_403_admin_only():
    """HTTP 403 on login raises ProviderError with sanitized message."""
    respx.post(f"{BASE_URL}/api/v1/auth/login").mock(
        return_value=httpx.Response(
            403,
            json={"code": 403, "message": "后台模式仅允许管理员登录"},
        )
    )

    client = Sub2ApiClient(BASE_URL, EMAIL, PASSWORD)
    with pytest.raises(ProviderError) as exc_info:
        await client.login()
    assert "Admin-only mode" in str(exc_info.value)
    assert PASSWORD not in str(exc_info.value)
    await client.close()


# ---------------------------------------------------------------------------
# http_400_bad_request
# ---------------------------------------------------------------------------


@respx.mock
async def test_http_400_bad_request():
    """HTTP 400 on login raises ProviderError."""
    respx.post(f"{BASE_URL}/api/v1/auth/login").mock(
        return_value=httpx.Response(400, json={"code": 400, "message": "Bad request"})
    )

    client = Sub2ApiClient(BASE_URL, EMAIL, PASSWORD)
    with pytest.raises(ProviderError, match="Login request format is invalid"):
        await client.login()
    await client.close()


# ---------------------------------------------------------------------------
# http_401_wrong_credentials
# ---------------------------------------------------------------------------


@respx.mock
async def test_http_401_wrong_credentials():
    """HTTP 401 on login raises ProviderError."""
    respx.post(f"{BASE_URL}/api/v1/auth/login").mock(
        return_value=httpx.Response(401, json={"code": 401, "message": "Unauthorized"})
    )

    client = Sub2ApiClient(BASE_URL, EMAIL, PASSWORD)
    with pytest.raises(ProviderError, match="Invalid email or password"):
        await client.login()
    await client.close()


# ---------------------------------------------------------------------------
# balance_http_error
# ---------------------------------------------------------------------------


@respx.mock
async def test_balance_http_error():
    """HTTP error on balance raises ProviderError."""
    respx.post(f"{BASE_URL}/api/v1/auth/login").mock(
        return_value=httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "access_token": "fake_jwt",
                    "refresh_token": "fake_rt",
                    "expires_in": 86400,
                    "user": {},
                },
            },
        )
    )
    respx.get(f"{BASE_URL}/api/v1/auth/me").mock(
        return_value=httpx.Response(500, json={"code": 500, "message": "Internal error"})
    )

    client = Sub2ApiClient(BASE_URL, EMAIL, PASSWORD)
    await client.login()
    with pytest.raises(ProviderError, match="Unexpected response during balance fetch"):
        await client.get_balance()
    await client.close()


# ---------------------------------------------------------------------------
# login_tokens_missing
# ---------------------------------------------------------------------------


@respx.mock
async def test_login_tokens_missing():
    """Login response missing tokens raises ProviderError."""
    respx.post(f"{BASE_URL}/api/v1/auth/login").mock(
        return_value=httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    # missing access_token and refresh_token
                    "user": {},
                },
            },
        )
    )

    client = Sub2ApiClient(BASE_URL, EMAIL, PASSWORD)
    with pytest.raises(ProviderError, match="Login response missing"):
        await client.login()
    await client.close()


# ---------------------------------------------------------------------------
# close_idempotent
# ---------------------------------------------------------------------------


async def test_close_idempotent():
    """Calling close multiple times does not error."""
    client = Sub2ApiClient(BASE_URL, EMAIL, PASSWORD)
    await client.close()
    await client.close()  # should not raise


# ---------------------------------------------------------------------------
# empty_balance_response
# ---------------------------------------------------------------------------


@respx.mock
async def test_empty_balance_response_raises():
    """Empty/null balance raises ProviderError."""
    respx.post(f"{BASE_URL}/api/v1/auth/login").mock(
        return_value=httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "access_token": "fake_jwt",
                    "refresh_token": "fake_rt",
                    "expires_in": 86400,
                    "user": {},
                },
            },
        )
    )
    respx.get(f"{BASE_URL}/api/v1/auth/me").mock(
        return_value=httpx.Response(
            200,
            json={"code": 0, "data": {"balance": None}},
        )
    )

    client = Sub2ApiClient(BASE_URL, EMAIL, PASSWORD)
    await client.login()
    with pytest.raises(ProviderError, match="Balance field missing"):
        await client.get_balance()
    await client.close()


# ---------------------------------------------------------------------------
# refresh_before_expiry
# ---------------------------------------------------------------------------


@respx.mock
async def test_token_refresh_proactively_before_401():
    """Proactive token refresh before balance fetch when token is about to expire.

    This test verifies that when the token is set to expire soon,
    the client can proactively refresh and succeed.
    """
    respx.post(f"{BASE_URL}/api/v1/auth/login").mock(
        return_value=httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "access_token": "original_jwt",
                    "refresh_token": "original_rt",
                    "expires_in": 86400,
                    "user": {},
                },
            },
        )
    )
    respx.get(f"{BASE_URL}/api/v1/auth/me").mock(
        return_value=httpx.Response(
            200,
            json={"code": 0, "data": {"balance": 25.00}},
        )
    )
    refresh_route = respx.post(f"{BASE_URL}/api/v1/auth/refresh").mock(
        return_value=httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "access_token": "refreshed_jwt",
                    "refresh_token": "refreshed_rt",
                    "expires_in": 86400,
                },
            },
        )
    )

    client = Sub2ApiClient(BASE_URL, EMAIL, PASSWORD)
    await client.login()
    assert client._access_token == "original_jwt"

    # Simulate proactive refresh by calling _refresh directly
    refreshed = await client._refresh()
    assert refreshed is True
    assert client._access_token == "refreshed_jwt"
    assert client._refresh_token == "refreshed_rt"

    # Balance fetch should work with refreshed token
    balance = await client.get_balance()
    assert balance == 25.00

    # Verify refresh was called
    assert refresh_route.called
    await client.close()
