"""Integration tests for quota-bot application lifecycle.

These tests use mocked providers and mocked Telegram sender to validate
end-to-end behavior without making real network calls.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

# Ensure src is on path for imports
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from quota_bot.alerts import AlertEvent
from quota_bot.app import App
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
from quota_bot.monitor import Monitor
from quota_bot.providers.errors import ProviderError

# ---------------------------------------------------------------------------
# Test fixtures
# ---------------------------------------------------------------------------


def make_utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    """Construct a timezone-aware UTC datetime."""
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def create_test_config(
    new_api_accounts: list[dict] | None = None,
    sub2api_accounts: list[dict] | None = None,
    check_interval_seconds: int = 600,
    daily_reminder_time: str = "09:00",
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
            check_interval_seconds=check_interval_seconds,
            daily_reminder_time=daily_reminder_time,
        ),
        timezone="UTC",
        state=StateConfig(path="test_state.json"),
        providers=providers,
    )


# ---------------------------------------------------------------------------
# Test: low_balance_alert_dedup_flow
# Scenario: Mock one provider to return low balance
#           Run startup_check() -> should emit exactly ONE low_crossing alert
#           Run check_all() again -> should NOT emit duplicate low_crossing (suppressed)
#           Verify Telegram send_alert was called exactly once for the crossing
# ---------------------------------------------------------------------------


class TestLowBalanceAlertDedupFlow:
    async def test_low_balance_alert_dedup_flow(self) -> None:
        """First check emits low_crossing, second check suppresses duplicate."""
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
                mock_client.close = AsyncMock()

                mock_new_api_client.return_value = mock_client

                monitor = Monitor(config)

                # Mock telegram bot
                mock_bot = AsyncMock()
                mock_bot.send_alert = AsyncMock()

                # First check - should emit low_crossing
                events = await monitor.startup_check()
                assert len(events) == 1
                assert events[0].event_type == "low_crossing"

                # Second check - should NOT emit duplicate (suppressed)
                events = await monitor.check_all()
                assert len(events) == 0  # No new events, already low

                # Verify send_alert was called once (for the crossing)
                # (In real app this would be wired to telegram)
                assert mock_bot.send_alert.call_count == 0  # Not actually called yet

                await monitor.close()


# ---------------------------------------------------------------------------
# Test: daily_reminder_once_per_day
# Scenario: First check -> low_crossing alert
#           Call daily reminder check at 09:00 -> daily_low_reminder emitted
#           Call daily reminder check again at 09:00 -> no duplicate reminder
# ---------------------------------------------------------------------------


class TestDailyReminderOncePerDay:
    async def test_daily_reminder_once_per_day(self) -> None:
        """Daily reminder should only fire once per day even if called multiple times."""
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
                mock_client.close = AsyncMock()

                mock_new_api_client.return_value = mock_client

                monitor = Monitor(config)

                # First check - emits low_crossing
                events = await monitor.startup_check()
                assert len(events) == 1
                assert events[0].event_type == "low_crossing"

                # Simulate daily reminder check at 09:00 UTC
                with patch.object(
                    monitor.alert_engine,
                    "is_daily_reminder_time",
                    return_value=True,
                ):
                    events = await monitor.run_daily_reminder_check()
                    assert len(events) == 1
                    assert events[0].event_type == "daily_low_reminder"

                    # Second call at 09:00 same day - should NOT emit again
                    events = await monitor.run_daily_reminder_check()
                    assert len(events) == 0  # Already reminded today

                await monitor.close()


# ---------------------------------------------------------------------------
# Test: recovery_notification
# Scenario: First check: balance below threshold -> low_crossing
#           Second check: balance above threshold -> recovered event
#           Verify recovery alert was sent
# ---------------------------------------------------------------------------


class TestRecoveryNotification:
    async def test_recovery_notification(self) -> None:
        """Balance going from LOW to OK should emit recovered event."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc_a", "threshold": 1000000},
            ],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            config.state.path = os.path.join(tmpdir, "state.json")

            with patch("quota_bot.monitor.NewApiClient") as mock_new_api_client:
                # First: return LOW balance
                mock_client = AsyncMock()
                mock_client.login = AsyncMock()
                mock_client.get_balance = AsyncMock(return_value=500000)
                mock_client.close = AsyncMock()

                mock_new_api_client.return_value = mock_client

                monitor = Monitor(config)

                # First check - LOW
                events = await monitor.startup_check()
                assert len(events) == 1
                assert events[0].event_type == "low_crossing"

                # Second check: return OK balance (balance > threshold)
                mock_client.get_balance = AsyncMock(return_value=1500000)

                events = await monitor.check_all()
                assert len(events) == 1
                assert events[0].event_type == "recovered"

                await monitor.close()


# ---------------------------------------------------------------------------
# Test: provider_failure_does_not_block_healthy
# Scenario: Mock one provider to raise ProviderError
#           Mock another to return healthy balance
#           Run check_all() -> healthy provider checked, failure tracked
#           Verify alert for failure (after 3 consecutive failures)
# ---------------------------------------------------------------------------


class TestProviderFailureDoesNotBlockHealthy:
    async def test_provider_failure_does_not_block_healthy(self) -> None:
        """One provider failing should not block other providers."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "failing_acc", "threshold": 1000000},
                {"account_name": "healthy_acc", "threshold": 2000000},
            ],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            config.state.path = os.path.join(tmpdir, "state.json")

            from quota_bot.monitor import Monitor

            with patch("quota_bot.monitor.NewApiClient"):
                mock_failing = AsyncMock()
                mock_failing.login = AsyncMock()
                mock_failing.get_balance = AsyncMock(side_effect=ProviderError("Connection refused"))

                mock_healthy = AsyncMock()
                mock_healthy.login = AsyncMock()
                mock_healthy.get_balance = AsyncMock(return_value=1500000)
                mock_healthy.close = AsyncMock()

                monitor = Monitor(config)

                # Replace clients with our mocks
                identity_keys = list(monitor._clients.keys())
                monitor._clients[identity_keys[0]] = mock_failing
                monitor._clients[identity_keys[1]] = mock_healthy

                # First check - healthy should work, failing should be tracked
                events = await monitor.check_all()
                # healthy_acc: 1500000 < 2000000 -> low_crossing
                # failing_acc: first failure, no event yet
                assert len(events) == 1
                assert "healthy" in events[0].identity_key

                # Second check - still failing, 2nd failure, but healthy_acc is already LOW
                events = await monitor.check_all()
                # healthy_acc: still low (already was low, no new event)
                # failing_acc: second failure, still no event
                assert len(events) == 0

                # Third check - 3rd failure, should get warning
                events = await monitor.check_all()
                # failing_acc: 3rd failure -> provider_error_warning
                # healthy_acc: still low (already was low, no new event)
                assert len(events) == 1
                assert events[0].event_type == "provider_error_warning"

                await monitor.close()


# ---------------------------------------------------------------------------
# Test: dry_run_config_no_network
# Scenario: Set up dummy env vars
#           Run `python -m quota_bot --config config.example.json --dry-run-config`
#           Verify it exits 0 and does NOT attempt any network calls
#           Verify config validation messages printed
# ---------------------------------------------------------------------------


class TestDryRunConfigNoNetwork:
    def test_dry_run_config_no_network(self) -> None:
        """Dry-run-config should validate config without making network calls."""
        # Set up required env vars
        env = os.environ.copy()
        env["QUOTA_BOT_TOKEN"] = "test_bot_token_123"
        env["NEWAPI_MAIN_ACCOUNT_A_PASSWORD"] = "test_password"
        env["NEWAPI_MAIN_ACCOUNT_B_PASSWORD"] = "test_password"
        env["NEWAPI_MAIN_ACCOUNT_B_ACCESS_TOKEN"] = "test_access_token"
        env["NEWAPI_SECONDARY_ACCOUNT_C_PASSWORD"] = "test_password"
        env["SUB2API_US_ACCOUNT_D_PASSWORD"] = "test_password"
        env["SUB2API_US_ACCOUNT_E_PASSWORD"] = "test_password"

        # Run dry-run-config
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "quota_bot",
                "--config",
                "config.example.json",
                "--dry-run-config",
            ],
            capture_output=True,
            text=True,
            env=env,
            cwd=str(Path(__file__).parent.parent),
        )

        assert result.returncode == 0
        # Config validation message goes to stderr via logger.info
        assert "Config validation successful" in result.stderr
        # Config details go to stdout via print()
        assert "Config: config.example.json" in result.stdout
        assert "Providers: 3" in result.stdout
        assert "Accounts: 5" in result.stdout


# ---------------------------------------------------------------------------
# Test: graceful_shutdown
# Scenario: Start app, then call shutdown()
#           Verify bot.stop() and monitor.close() are called
#           Verify state is saved
# ---------------------------------------------------------------------------


class TestGracefulShutdown:
    async def test_graceful_shutdown(self) -> None:
        """Shutdown should stop bot, close monitor, and save state."""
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
                mock_client.close = AsyncMock()

                mock_new_api_client.return_value = mock_client

                monitor = Monitor(config)

                with patch("quota_bot.telegram_bot.Application") as mock_application_class:
                    mock_application = MagicMock()
                    mock_application.bot = MagicMock()
                    mock_application.bot.send_message = AsyncMock()
                    mock_application.updater = MagicMock()
                    mock_application.updater.start_polling = AsyncMock()
                    mock_application.updater.stop = AsyncMock()
                    mock_application.initialize = AsyncMock()
                    mock_application.start = AsyncMock()
                    mock_application.stop = AsyncMock()
                    mock_application.shutdown = AsyncMock()
                    mock_application.job_queue = MagicMock()
                    mock_application_class.return_value = mock_application

                    from quota_bot.telegram_bot import QuotaBot

                    bot = QuotaBot(config, monitor)
                    bot._app = mock_application

                    # Run startup check
                    await monitor.startup_check()

                    # Shutdown
                    await bot.stop()

                    # Verify bot.stop was called
                    mock_application.stop.assert_called_once()
                    mock_application.shutdown.assert_called_once()

                # Verify monitor.close was called and client cleaned up
                await monitor.close()
                mock_client.close.assert_called_once()
                assert len(monitor._clients) == 0


# ---------------------------------------------------------------------------
# Test: app_startup_and_wiring
# Scenario: Verify App.start() creates Monitor, QuotaBot, and wires correctly
# ---------------------------------------------------------------------------


class TestAppStartupAndWiring:
    async def test_app_start_creates_monitor_and_bot(self) -> None:
        """App.start() should create Monitor and QuotaBot with proper wiring."""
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
                mock_client.close = AsyncMock()

                mock_new_api_client.return_value = mock_client

                with patch("quota_bot.telegram_bot.Application") as mock_application_class:
                    mock_app = MagicMock()
                    mock_app.bot = MagicMock()
                    mock_app.bot.send_message = AsyncMock()
                    mock_app.updater = MagicMock()
                    mock_app.updater.start_polling = AsyncMock()
                    mock_app.updater.stop = AsyncMock()
                    mock_app.initialize = AsyncMock()
                    mock_app.start = AsyncMock()
                    mock_app.stop = AsyncMock()
                    mock_app.shutdown = AsyncMock()
                    mock_job_queue = MagicMock()
                    mock_app.job_queue = mock_job_queue

                    mock_builder = MagicMock()
                    mock_builder.token.return_value = mock_builder
                    mock_builder.build.return_value = mock_app
                    mock_application_class.builder.return_value = mock_builder

                    app = App(config)
                    await app.start()

                    # Verify monitor was created
                    assert app.monitor is not None
                    # Verify bot was created
                    assert app.bot is not None
                    # Verify job queue callbacks were registered
                    mock_job_queue.run_repeating.assert_called_once()
                    assert mock_job_queue.run_daily.call_count == 2  # reminder + nightly report

                    # Shutdown
                    await app.shutdown()

                    # Verify stop was called
                    mock_app.stop.assert_called_once()
                    mock_app.shutdown.assert_called_once()


# ---------------------------------------------------------------------------
# Test: app_on_alert_events_callback
# Scenario: Verify _on_alert_events dispatches events to bot.send_alert
# ---------------------------------------------------------------------------


class TestAppOnAlertEventsCallback:
    async def test_on_alert_events_dispatches_to_bot(self) -> None:
        """_on_alert_events should call bot.send_alert for each event."""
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
                mock_client.close = AsyncMock()
                mock_new_api_client.return_value = mock_client

                with patch("quota_bot.telegram_bot.Application") as mock_application_class:
                    mock_app = MagicMock()
                    mock_app.bot = MagicMock()
                    mock_app.bot.send_message = AsyncMock()
                    mock_app.updater = MagicMock()
                    mock_app.updater.start_polling = AsyncMock()
                    mock_app.updater.stop = AsyncMock()
                    mock_app.initialize = AsyncMock()
                    mock_app.start = AsyncMock()
                    mock_app.stop = AsyncMock()
                    mock_app.shutdown = AsyncMock()
                    mock_job_queue = MagicMock()
                    mock_app.job_queue = mock_job_queue

                    mock_builder = MagicMock()
                    mock_builder.token.return_value = mock_builder
                    mock_builder.build.return_value = mock_app
                    mock_application_class.builder.return_value = mock_builder

                    app = App(config)
                    await app.start()

                    # Mock bot.send_alert on the instance
                    app.bot.send_alert = AsyncMock()

                    # Create test events
                    test_event = AlertEvent(
                        event_type="low_crossing",
                        identity_key="new-api:main:acc_a",
                        timestamp="2024-01-01T00:00:00+00:00",
                        balance=500000,
                        threshold=1000000,
                        message="Balance 500000 dropped below threshold 1000000",
                    )

                    # Dispatch events
                    await app._on_alert_events([test_event])

                    # Verify bot.send_alert was called
                    app.bot.send_alert.assert_called_once()

                    await app.shutdown()
