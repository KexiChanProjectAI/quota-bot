"""Tests for XixiApiClient."""

from __future__ import annotations

import httpx
import pytest
import respx

from quota_bot.providers.errors import ProviderError
from quota_bot.providers.xixi_api import DEFAULT_UNIT, ENDPOINTS, XixiApiClient

BASE_URL = "https://xixiapi.cc"
API_KEY = "sk-test-fake-api-key-1234567890"
INSTANCE_NAME = "xixiapi-test"


# ---------------------------------------------------------------------------
# happy_path_first_endpoint
# ---------------------------------------------------------------------------


@respx.mock
async def test_happy_path_first_endpoint():
    """First endpoint /v1/usage returns 200 with balance+unit; get_balance returns it."""
    respx.get(f"{BASE_URL}/v1/usage").mock(
        return_value=httpx.Response(
            200,
            json={"balance": 95219.83539979, "remaining": "...", "unit": "USD"},
        )
    )

    client = XixiApiClient(BASE_URL, API_KEY, instance_name=INSTANCE_NAME)
    balance = await client.get_balance()
    assert balance == pytest.approx(95219.83539979)
    assert client.get_last_unit() == "USD"
    await client.close()


# ---------------------------------------------------------------------------
# numeric_string_balance
# ---------------------------------------------------------------------------


@respx.mock
async def test_numeric_string_balance():
    """Numeric string balance is accepted and converted to float."""
    respx.get(f"{BASE_URL}/v1/usage").mock(return_value=httpx.Response(200, json={"balance": "12.34", "unit": "USD"}))

    client = XixiApiClient(BASE_URL, API_KEY, instance_name=INSTANCE_NAME)
    balance = await client.get_balance()
    assert balance == 12.34
    assert client.get_last_unit() == "USD"
    await client.close()


# ---------------------------------------------------------------------------
# fallback_to_next_endpoint
# ---------------------------------------------------------------------------


@respx.mock
async def test_fallback_to_next_endpoint():
    """/v1/usage has no balance key, /v1/user/balance fails, /user/balance succeeds."""
    respx.get(f"{BASE_URL}/v1/usage").mock(return_value=httpx.Response(200, json={"foo": "bar"}))
    respx.get(f"{BASE_URL}/v1/user/balance").mock(return_value=httpx.Response(404, json={"error": "not found"}))
    respx.get(f"{BASE_URL}/user/balance").mock(return_value=httpx.Response(200, json={"balance": 7.5, "unit": "USD"}))

    client = XixiApiClient(BASE_URL, API_KEY, instance_name=INSTANCE_NAME)
    balance = await client.get_balance()
    assert balance == 7.5
    assert client.get_last_unit() == "USD"
    await client.close()


# ---------------------------------------------------------------------------
# unit_defaults_to_usd_when_missing
# ---------------------------------------------------------------------------


@respx.mock
async def test_unit_defaults_to_usd_when_missing():
    """When the response omits 'unit', get_last_unit() defaults to USD."""
    respx.get(f"{BASE_URL}/v1/usage").mock(return_value=httpx.Response(200, json={"balance": 1.23}))

    client = XixiApiClient(BASE_URL, API_KEY, instance_name=INSTANCE_NAME)
    balance = await client.get_balance()
    assert balance == 1.23
    assert client.get_last_unit() == DEFAULT_UNIT
    assert client.get_last_unit() == "USD"
    await client.close()


# ---------------------------------------------------------------------------
# all_endpoints_fail_raises_provider_error_no_secret_leak
# ---------------------------------------------------------------------------


@respx.mock
async def test_all_endpoints_fail_raises_provider_error_no_secret_leak():
    """All endpoints fail (mix of non-200 and missing-balance) -> ProviderError, no api_key in msg."""
    for endpoint in ENDPOINTS:
        respx.get(f"{BASE_URL}{endpoint}").mock(return_value=httpx.Response(404, json={"error": "not found"}))

    client = XixiApiClient(BASE_URL, API_KEY, instance_name=INSTANCE_NAME)
    with pytest.raises(ProviderError) as exc_info:
        await client.get_balance()
    msg = str(exc_info.value)
    assert "no endpoint returned a valid 'balance' field" in msg
    # Sanitized: must not include the api key
    assert API_KEY not in msg
    await client.close()


# ---------------------------------------------------------------------------
# login_is_noop_no_http_call
# ---------------------------------------------------------------------------


@respx.mock
async def test_login_is_noop_no_http_call():
    """login() does not raise and does not make any HTTP request."""
    # No respx routes registered at all; if login() tried to call the server,
    # respx would either pass through (real network) or raise on the missing
    # route. Neither happens because login() is a no-op.
    client = XixiApiClient(BASE_URL, API_KEY, instance_name=INSTANCE_NAME)
    result = await client.login()
    assert result is None
    # Also call with force=True; should still be a no-op
    result2 = await client.login(force=True)
    assert result2 is None
    await client.close()


# ---------------------------------------------------------------------------
# headers_include_both_authorization_and_x_api_key
# ---------------------------------------------------------------------------


@respx.mock
async def test_headers_include_both_authorization_and_x_api_key():
    """get_balance sends both Authorization: Bearer <key> and X-API-Key: <key>."""
    route = respx.get(f"{BASE_URL}/v1/usage").mock(
        return_value=httpx.Response(200, json={"balance": 1.0, "unit": "USD"})
    )

    client = XixiApiClient(BASE_URL, API_KEY, instance_name=INSTANCE_NAME)
    await client.get_balance()
    assert route.called
    request = route.calls.last.request
    assert request.headers["Authorization"] == f"Bearer {API_KEY}"
    assert request.headers["X-API-Key"] == API_KEY
    assert request.headers["Accept"] == "application/json"
    await client.close()


# ---------------------------------------------------------------------------
# close_idempotent
# ---------------------------------------------------------------------------


async def test_close_idempotent():
    """Calling close multiple times does not error."""
    client = XixiApiClient(BASE_URL, API_KEY, instance_name=INSTANCE_NAME)
    await client.close()
    await client.close()  # should not raise
