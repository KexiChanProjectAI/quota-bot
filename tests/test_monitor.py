"""Comprehensive tests for Monitor class."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

# Ensure src is on path for imports
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from quota_bot.config import (
    AppConfig,
    NewApiAccountConfig,
    NewApiProviderConfig,
    ScheduleConfig,
    StateConfig,
    Sub2ApiAccountConfig,
    Sub2ApiProviderConfig,
    TelegramConfig,
)
from quota_bot.providers.errors import ProviderError, Unsupported2FAError

# ---------------------------------------------------------------------------
# Test fixtures
# ---------------------------------------------------------------------------


def make_utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    """Construct a timezone-aware UTC datetime."""
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def create_test_config(
    new_api_accounts: list[dict] | None = None,
    sub2api_accounts: list[dict] | None = None,
) -> AppConfig:
    """Create a test configuration with minimal required fields."""
    # Set up env vars for passwords
    os.environ["TEST_PASSWORD"] = "test_password"
    os.environ["TEST_ACCESS_TOKEN"] = "test_access_token"
    os.environ["TEST_BOT_TOKEN"] = "test_bot_token_123"

    providers = []

    if new_api_accounts:
        for acc in new_api_accounts:
            provider = NewApiProviderConfig(
                provider_type="new-api",
                instance_name=acc.get("instance_name", "main"),
                accounts=[
                    NewApiAccountConfig(
                        account_name=acc["account_name"],
                        base_url=acc.get("base_url", "http://localhost:3001"),
                        username=acc.get("username", "testuser"),
                        password_env="TEST_PASSWORD",
                        threshold=acc.get("threshold", 1000000),
                        access_token_env=acc.get("access_token_env"),
                    )
                ],
            )
            providers.append(provider)

    if sub2api_accounts:
        for acc in sub2api_accounts:
            provider = Sub2ApiProviderConfig(
                provider_type="sub2api",
                instance_name=acc.get("instance_name", "default"),
                accounts=[
                    Sub2ApiAccountConfig(
                        account_name=acc["account_name"],
                        base_url=acc.get("base_url", "https://crs.example.com"),
                        email=acc.get("email", "test@example.com"),
                        password_env="TEST_PASSWORD",
                        threshold=acc.get("threshold", 10.0),
                    )
                ],
            )
            providers.append(provider)

    return AppConfig(
        telegram=TelegramConfig(
            bot_token_env="TEST_BOT_TOKEN",
            allowed_chat_id=-1001234567890,
        ),
        schedule=ScheduleConfig(
            check_interval_seconds=600,
            daily_reminder_time="09:00",
        ),
        timezone="UTC",
        state=StateConfig(path="test_state.json"),
        providers=providers,
    )


# ---------------------------------------------------------------------------
# Test: startup_check_runs_immediately
# Scenario: Create monitor, call startup_check(), verify all accounts are checked
# ---------------------------------------------------------------------------


class TestStartupCheckRunsImmediately:
    async def test_startup_check_runs_immediately(self) -> None:
        """Create monitor, call startup_check(), verify all accounts are checked."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc_a", "threshold": 1000000},
                {"account_name": "acc_b", "threshold": 2000000},
            ],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            config.state.path = os.path.join(tmpdir, "state.json")

            with patch("quota_bot.monitor.NewApiClient") as mock_new_api_client:
                mock_client_a = AsyncMock()
                mock_client_a.login = AsyncMock()
                mock_client_a.get_balance = AsyncMock(return_value=500000)

                mock_client_b = AsyncMock()
                mock_client_b.login = AsyncMock()
                mock_client_b.get_balance = AsyncMock(return_value=1500000)

                def create_client(base_url, username, password, access_token=None):
                    if username == "testuser" and base_url == "http://localhost:3001":
                        # Return different mocks for different accounts based on some property
                        if access_token:
                            return mock_client_b
                        return mock_client_a
                    return mock_client_a

                mock_new_api_client.side_effect = create_client

                from quota_bot.monitor import Monitor

                monitor = Monitor(config)

                events = await monitor.startup_check()

                # acc_a (500000 < 1000000) should emit low_crossing
                # acc_b (1500000 < 2000000) should emit low_crossing
                assert len(events) == 2
                assert all(e.event_type == "low_crossing" for e in events)

                await monitor.close()


# ---------------------------------------------------------------------------
# Test: periodic_check_interval
# Scenario: Verify check_all() is callable and returns events
# ---------------------------------------------------------------------------


class TestPeriodicCheckInterval:
    async def test_check_all_returns_events(self) -> None:
        """Verify check_all() is callable and returns events."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc_a", "threshold": 1000000},
            ],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            config.state.path = os.path.join(tmpdir, "state.json")

            with patch("quota_bot.monitor.NewApiClient") as mock_new_api_client:
                mock_client = AsyncMock()
                mock_client.login = AsyncMock()
                mock_client.get_balance = AsyncMock(return_value=500000)

                mock_new_api_client.return_value = mock_client

                from quota_bot.monitor import Monitor

                monitor = Monitor(config)

                events = await monitor.check_all()

                assert len(events) == 1
                assert events[0].event_type == "low_crossing"

                await monitor.close()


# ---------------------------------------------------------------------------
# Test: partial_failure_independent
# Scenario: Mock one provider to raise ProviderError, another to succeed.
#           Verify healthy provider still checked, error provider tracked.
# ---------------------------------------------------------------------------


class TestPartialFailureIndependent:
    async def test_partial_failure_does_not_block_healthy_providers(self) -> None:
        """Mock one provider to raise ProviderError, another to succeed."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "failing_acc", "threshold": 1000000},
                {"account_name": "healthy_acc", "threshold": 2000000},
            ],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            config.state.path = os.path.join(tmpdir, "state.json")

            with patch("quota_bot.monitor.NewApiClient") as _:
                mock_failing = AsyncMock()
                mock_failing.login = AsyncMock()
                mock_failing.get_balance = AsyncMock(side_effect=ProviderError("Connection refused"))

                mock_healthy = AsyncMock()
                mock_healthy.login = AsyncMock()
                mock_healthy.get_balance = AsyncMock(return_value=1500000)

                def create_client(base_url, username, password, access_token=None):
                    if "failing" in username or "failing" in str(base_url):
                        return mock_failing
                    return mock_healthy

                # We need to check by identity key - patch the clients dict directly
                from quota_bot.monitor import Monitor

                monitor = Monitor(config)

                # Manually replace clients with our mocks
                identity_keys = list(monitor._clients.keys())
                monitor._clients[identity_keys[0]] = mock_failing
                monitor._clients[identity_keys[1]] = mock_healthy

                events = await monitor.check_all()

                # healthy_acc should emit low_crossing (1500000 < 2000000)
                # failing_acc should not emit error event on first failure (need 3)
                assert len(events) == 1
                assert events[0].event_type == "low_crossing"
                assert "healthy" in events[0].identity_key

                # Check state was saved
                import json

                with open(config.state.path) as f:
                    saved_state = json.load(f)
                assert "accounts" in saved_state

                await monitor.close()


# ---------------------------------------------------------------------------
# Test: sanitized_error_events
# Scenario: Provider raises ProviderError with message containing secret.
#           Verify alert_engine.process_error() is called with sanitized message.
# ---------------------------------------------------------------------------


class TestSanitizedErrorEvents:
    async def test_error_message_sanitized(self) -> None:
        """Provider raises ProviderError, verify sanitized message used."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc_a", "threshold": 1000000},
            ],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            config.state.path = os.path.join(tmpdir, "state.json")

            from quota_bot.monitor import Monitor

            with patch("quota_bot.monitor.NewApiClient") as mock_new_api_client:
                # Create mock that raises ProviderError with secret
                mock_client = AsyncMock()
                mock_client.login = AsyncMock(
                    side_effect=ProviderError("Login failed: password=super_secret_password token=my_token_12345")
                )
                mock_client.get_balance = AsyncMock()

                mock_new_api_client.return_value = mock_client

                monitor = Monitor(config)

                # Trigger 3 failures to get warning event
                for _ in range(3):
                    events = await monitor.check_account(list(monitor._clients.keys())[0])

                # After 3 failures, should get provider_error_warning
                assert len(events) == 1
                assert events[0].event_type == "provider_error_warning"
                # Verify sanitization - no secrets in message
                assert "super_secret_password" not in events[0].message
                assert "my_token_12345" not in events[0].message
                assert "[REDACTED]" in events[0].message

                await monitor.close()


# ---------------------------------------------------------------------------
# Test: state_saved_after_check
# Scenario: After check_all(), verify state file is written
# ---------------------------------------------------------------------------


class TestStateSavedAfterCheck:
    async def test_state_saved_after_check(self) -> None:
        """After check_all(), verify state file is written."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc_a", "threshold": 1000000},
            ],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = os.path.join(tmpdir, "state.json")
            config.state.path = state_path

            with patch("quota_bot.monitor.NewApiClient") as mock_new_api_client:
                mock_client = AsyncMock()
                mock_client.login = AsyncMock()
                mock_client.get_balance = AsyncMock(return_value=500000)

                mock_new_api_client.return_value = mock_client

                from quota_bot.monitor import Monitor

                monitor = Monitor(config)

                await monitor.check_all()

                # Verify state file was written
                assert os.path.exists(state_path)

                with open(state_path) as f:
                    saved_state = json.load(f)

                assert "accounts" in saved_state
                assert "last_check_at" in saved_state

                await monitor.close()


# ---------------------------------------------------------------------------
# Test: new_api_threshold_uses_raw_quota
# Scenario: Verify new-api account passes raw quota threshold to process_balance
# ---------------------------------------------------------------------------


class TestNewApiThresholdUsesRawQuota:
    async def test_new_api_uses_raw_quota_threshold(self) -> None:
        """Verify new-api account passes raw quota threshold, not USD converted."""
        config = create_test_config(
            new_api_accounts=[
                {
                    "account_name": "acc_a",
                    "threshold": 1000000,  # raw quota
                },
            ],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            config.state.path = os.path.join(tmpdir, "state.json")

            from quota_bot.monitor import Monitor

            with patch("quota_bot.monitor.NewApiClient") as mock_new_api_client:
                mock_client = AsyncMock()
                mock_client.login = AsyncMock()
                # Return raw quota of 500000 (which would be ~$1 USD if converted)
                mock_client.get_balance = AsyncMock(return_value=500000)

                mock_new_api_client.return_value = mock_client

                monitor = Monitor(config)

                events = await monitor.check_all()

                # 500000 <= 1000000 (raw quota) → should emit low_crossing
                assert len(events) == 1
                assert events[0].event_type == "low_crossing"
                assert events[0].threshold == 1000000  # raw quota, not USD
                assert events[0].balance == 500000  # raw quota

                await monitor.close()


# ---------------------------------------------------------------------------
# Test: sub2api_threshold_uses_usd
# Scenario: Verify sub2api account passes USD float threshold to process_balance
# ---------------------------------------------------------------------------


class TestSub2ApiThresholdUsesUsd:
    async def test_sub2api_uses_usd_threshold(self) -> None:
        """Verify sub2api account passes USD float threshold to process_balance."""
        config = create_test_config(
            sub2api_accounts=[
                {
                    "account_name": "acc_a",
                    "threshold": 10.0,  # USD
                },
            ],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            config.state.path = os.path.join(tmpdir, "state.json")

            from quota_bot.monitor import Monitor

            with patch("quota_bot.monitor.Sub2ApiClient") as mock_sub2_api_client:
                mock_client = AsyncMock()
                mock_client.login = AsyncMock()
                # Return USD balance of 5.0
                mock_client.get_balance = AsyncMock(return_value=5.0)

                mock_sub2_api_client.return_value = mock_client

                monitor = Monitor(config)

                events = await monitor.check_all()

                # 5.0 <= 10.0 (USD) → should emit low_crossing
                assert len(events) == 1
                assert events[0].event_type == "low_crossing"
                assert events[0].threshold == 10.0  # USD
                assert events[0].balance == 5.0  # USD

                await monitor.close()


# ---------------------------------------------------------------------------
# Test: unsupported_2fa_skipped
# Scenario: Provider raises Unsupported2FAError → account skipped, warning logged
# ---------------------------------------------------------------------------


class TestUnsupported2FASkipped:
    async def test_unsupported_2fa_skipped(self) -> None:
        """Provider raises Unsupported2FAError → account skipped, warning logged."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc_a", "threshold": 1000000},
            ],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            config.state.path = os.path.join(tmpdir, "state.json")

            from quota_bot.monitor import Monitor

            with patch("quota_bot.monitor.NewApiClient") as mock_new_api_client:
                mock_client = AsyncMock()
                mock_client.login = AsyncMock(
                    side_effect=Unsupported2FAError("new-api:main:acc_a: 2FA is required but not supported in v1")
                )
                mock_client.get_balance = AsyncMock()

                mock_new_api_client.return_value = mock_client

                monitor = Monitor(config)

                events = await monitor.check_account(list(monitor._clients.keys())[0])

                # Should get error events (after 3 failures)
                # First call: 1 failure, no event
                # Second call: 2 failures, no event
                # Third call: 3 failures, warning event
                assert len(events) == 0  # First failure - no event yet

                # Call 2 more times to trigger warning
                await monitor.check_account(list(monitor._clients.keys())[0])
                events = await monitor.check_account(list(monitor._clients.keys())[0])

                assert len(events) == 1
                assert events[0].event_type == "provider_error_warning"

                await monitor.close()


# ---------------------------------------------------------------------------
# Test: client_cleanup
# Scenario: Monitor.close() closes all provider clients
# ---------------------------------------------------------------------------


class TestClientCleanup:
    async def test_close_closes_all_clients(self) -> None:
        """Monitor.close() closes all provider clients."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc_a", "threshold": 1000000},
                {"account_name": "acc_b", "threshold": 2000000},
            ],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            config.state.path = os.path.join(tmpdir, "state.json")

            from quota_bot.monitor import Monitor

            with patch("quota_bot.monitor.NewApiClient") as mock_new_api_client:
                mock_client_a = AsyncMock()
                mock_client_a.login = AsyncMock()
                mock_client_a.get_balance = AsyncMock(return_value=500000)
                mock_client_a.close = AsyncMock()

                mock_client_b = AsyncMock()
                mock_client_b.login = AsyncMock()
                mock_client_b.get_balance = AsyncMock(return_value=1500000)
                mock_client_b.close = AsyncMock()

                # Return different mocks
                call_count = 0

                def create_client(*args, **kwargs):
                    nonlocal call_count
                    call_count += 1
                    if call_count == 1:
                        return mock_client_a
                    return mock_client_b

                mock_new_api_client.side_effect = create_client

                monitor = Monitor(config)

                await monitor.close()

                mock_client_a.close.assert_called_once()
                mock_client_b.close.assert_called_once()
                assert len(monitor._clients) == 0


# ---------------------------------------------------------------------------
# Test: daily_reminder_check
# Scenario: Verify run_daily_reminder_check processes LOW accounts at 09:00
# ---------------------------------------------------------------------------


class TestDailyReminderCheck:
    async def test_daily_reminder_check_at_09_00(self) -> None:
        """Verify run_daily_reminder_check processes LOW accounts at 09:00."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc_a", "threshold": 1000000},
            ],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            config.state.path = os.path.join(tmpdir, "state.json")

            from quota_bot.monitor import Monitor

            with patch("quota_bot.monitor.NewApiClient") as mock_new_api_client:
                mock_client = AsyncMock()
                mock_client.login = AsyncMock()
                mock_client.get_balance = AsyncMock(return_value=500000)

                mock_new_api_client.return_value = mock_client

                monitor = Monitor(config)

                # First, make the account LOW
                await monitor.check_all()

                # Now patch is_daily_reminder_time to return True
                with patch.object(
                    monitor.alert_engine,
                    "is_daily_reminder_time",
                    return_value=True,
                ):
                    events = await monitor.run_daily_reminder_check()

                # Should emit daily_low_reminder
                assert len(events) == 1
                assert events[0].event_type == "daily_low_reminder"

                await monitor.close()

    async def test_daily_reminder_check_skips_non_low_accounts(self) -> None:
        """Verify run_daily_reminder_check skips non-LOW accounts."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc_a", "threshold": 1000000},
            ],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            config.state.path = os.path.join(tmpdir, "state.json")

            from quota_bot.monitor import Monitor

            with patch("quota_bot.monitor.NewApiClient") as mock_new_api_client:
                mock_client = AsyncMock()
                mock_client.login = AsyncMock()
                mock_client.get_balance = AsyncMock(return_value=1500000)  # OK, not LOW

                mock_new_api_client.return_value = mock_client

                monitor = Monitor(config)

                # Account is OK (not LOW)
                await monitor.check_all()

                # Even if it's reminder time, should not emit anything
                with patch.object(
                    monitor.alert_engine,
                    "is_daily_reminder_time",
                    return_value=True,
                ):
                    events = await monitor.run_daily_reminder_check()

                # No events since account was never LOW
                assert len(events) == 0

                await monitor.close()


# ---------------------------------------------------------------------------
# Test: multiple_providers_check_independently
# Scenario: new-api and sub2api both checked independently
# ---------------------------------------------------------------------------


class TestMultipleProvidersCheckIndependently:
    async def test_new_api_and_sub2api_both_checked(self) -> None:
        """new-api and sub2api both checked independently."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "newapi_acc", "threshold": 1000000},
            ],
            sub2api_accounts=[
                {"account_name": "sub2api_acc", "threshold": 10.0},
            ],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            config.state.path = os.path.join(tmpdir, "state.json")

            from quota_bot.monitor import Monitor

            with (
                patch("quota_bot.monitor.NewApiClient") as mock_new_api_client,
                patch("quota_bot.monitor.Sub2ApiClient") as mock_sub2_api_client,
            ):
                mock_newapi = AsyncMock()
                mock_newapi.login = AsyncMock()
                mock_newapi.get_balance = AsyncMock(return_value=500000)

                mock_sub2api = AsyncMock()
                mock_sub2api.login = AsyncMock()
                mock_sub2api.get_balance = AsyncMock(return_value=5.0)

                mock_new_api_client.return_value = mock_newapi
                mock_sub2_api_client.return_value = mock_sub2api

                monitor = Monitor(config)

                events = await monitor.check_all()

                # new-api: 500000 <= 1000000 → low_crossing
                # sub2api: 5.0 <= 10.0 → low_crossing
                assert len(events) == 2
                assert all(e.event_type == "low_crossing" for e in events)

                await monitor.close()


# ---------------------------------------------------------------------------
# Test: all_providers_fail
# Scenario: Every provider raises ProviderError - verify all tracked, no crash
# ---------------------------------------------------------------------------


class TestAllProvidersFail:
    async def test_all_providers_fail_all_tracked(self) -> None:
        """Every provider raises ProviderError - verify all tracked, no crash."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc_a", "threshold": 1000000},
                {"account_name": "acc_b", "threshold": 2000000},
            ],
            sub2api_accounts=[
                {"account_name": "acc_c", "threshold": 10.0},
            ],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            config.state.path = os.path.join(tmpdir, "state.json")

            from quota_bot.monitor import Monitor

            with (
                patch("quota_bot.monitor.NewApiClient") as mock_new_api_client,
                patch("quota_bot.monitor.Sub2ApiClient") as mock_sub2_api_client,
            ):
                mock_client_newapi = AsyncMock()
                mock_client_newapi.login = AsyncMock(side_effect=ProviderError("Connection refused"))
                mock_client_newapi.get_balance = AsyncMock(side_effect=ProviderError("Connection refused"))
                mock_client_newapi.close = AsyncMock()

                mock_client_sub2api = AsyncMock()
                mock_client_sub2api.login = AsyncMock(side_effect=ProviderError("Connection refused"))
                mock_client_sub2api.get_balance = AsyncMock(side_effect=ProviderError("Connection refused"))
                mock_client_sub2api.close = AsyncMock()

                def create_newapi_client(*args, **kwargs):
                    return mock_client_newapi

                def create_sub2api_client(*args, **kwargs):
                    return mock_client_sub2api

                mock_new_api_client.side_effect = create_newapi_client
                mock_sub2_api_client.side_effect = create_sub2api_client

                monitor = Monitor(config)

                identity_keys = list(monitor._clients.keys())
                assert len(identity_keys) == 3

                for identity_key in identity_keys:
                    for _ in range(3):
                        await monitor.check_account(identity_key)
                    assert monitor.state.accounts[identity_key].consecutive_failures == 3

                await monitor.close()

    async def test_all_providers_fail_emits_warnings(self) -> None:
        """Every provider fails 3 times - verify provider_error_warning emitted."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc_a", "threshold": 1000000},
            ],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            config.state.path = os.path.join(tmpdir, "state.json")

            from quota_bot.monitor import Monitor

            with patch("quota_bot.monitor.NewApiClient") as mock_new_api_client:
                mock_client = AsyncMock()
                mock_client.login = AsyncMock(side_effect=ProviderError("Connection refused"))
                mock_client.get_balance = AsyncMock(side_effect=ProviderError("Connection refused"))
                mock_new_api_client.return_value = mock_client

                monitor = Monitor(config)

                identity_key = list(monitor._clients.keys())[0]

                events = []
                for _ in range(3):
                    batch = await monitor.check_account(identity_key)
                    events.extend(batch)

                warning_events = [e for e in events if e.event_type == "provider_error_warning"]
                assert len(warning_events) == 1
                assert warning_events[0].identity_key == identity_key

                await monitor.close()
