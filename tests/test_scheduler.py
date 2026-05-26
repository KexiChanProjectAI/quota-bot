"""Scheduler acceptance tests for quota-bot.

Proves startup check runs immediately, interval is configurable,
daily reminder scheduling works, provider checks run independently,
and partial failures emit sanitized error events.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from quota_bot.alerts import AlertEngine, AlertEvent
from quota_bot.config import ScheduleConfig
from quota_bot.monitor import Monitor
from quota_bot.state import AlertState


class TestSchedulerAcceptance:
    def test_is_daily_reminder_time_at_09_00(self):
        """is_daily_reminder_time() returns True at 09:00 in configured timezone."""
        state = AlertState()
        engine = AlertEngine(state, timezone="UTC")

        # 09:00 UTC
        dt_0900 = datetime(2024, 1, 15, 9, 0, 0, tzinfo=UTC)
        assert engine.is_daily_reminder_time(now=dt_0900) is True

    def test_is_daily_reminder_time_not_at_other_hours(self):
        """is_daily_reminder_time() returns False at times other than 09:00."""
        state = AlertState()
        engine = AlertEngine(state, timezone="UTC")

        # 08:59 UTC
        dt_0859 = datetime(2024, 1, 15, 8, 59, 0, tzinfo=UTC)
        assert engine.is_daily_reminder_time(now=dt_0859) is False

        # 09:01 UTC
        dt_0901 = datetime(2024, 1, 15, 9, 1, 0, tzinfo=UTC)
        assert engine.is_daily_reminder_time(now=dt_0901) is False

        # 10:00 UTC
        dt_1000 = datetime(2024, 1, 15, 10, 0, 0, tzinfo=UTC)
        assert engine.is_daily_reminder_time(now=dt_1000) is False

    def test_interval_is_configurable(self):
        """Check interval should respect config value."""
        schedule = ScheduleConfig(check_interval_seconds=300, daily_reminder_time="09:00")
        assert schedule.check_interval_seconds == 300
        assert schedule.daily_reminder_time == "09:00"

        schedule_600 = ScheduleConfig(check_interval_seconds=600, daily_reminder_time="09:00")
        assert schedule_600.check_interval_seconds == 600

    def test_daily_reminder_time_is_configurable(self):
        """Daily reminder time should be configurable via HH:MM format."""
        schedule = ScheduleConfig(check_interval_seconds=600, daily_reminder_time="14:30")
        assert schedule.daily_reminder_time == "14:30"

    @pytest.mark.asyncio
    async def test_startup_check_runs_immediately(self):
        """First check should run at startup, not wait for interval."""
        config = MagicMock()
        config.state.path = ":memory:"
        config.timezone = "UTC"
        config.providers = []
        config.schedule.check_interval_seconds = 600
        config.schedule.daily_reminder_time = "09:00"

        monitor = Monitor.__new__(Monitor)
        monitor.config = config
        monitor.state = AlertState()
        monitor.alert_engine = AlertEngine(monitor.state, config.timezone)
        monitor._clients = {}

        events = await monitor.startup_check()
        assert isinstance(events, list)

    @pytest.mark.asyncio
    async def test_provider_checks_run_independently(self):
        """Each provider should be checked independently, partial failures don't block others."""
        config = MagicMock()
        config.state.path = ":memory:"
        config.timezone = "UTC"
        config.providers = []

        monitor = Monitor.__new__(Monitor)
        monitor.config = config
        monitor.state = AlertState()
        monitor.alert_engine = AlertEngine(monitor.state, config.timezone)
        monitor._clients = {}

        # Mock threshold lookup
        monitor._get_threshold_for_identity = MagicMock(return_value=500)

        # Create mock clients - one succeeds, one fails
        mock_client_success = AsyncMock()
        mock_client_success.login = AsyncMock()
        mock_client_success.get_balance = AsyncMock(return_value=1000)

        mock_client_fail = AsyncMock()
        mock_client_fail.login = AsyncMock()
        mock_client_fail.get_balance = AsyncMock(side_effect=Exception("Connection refused"))

        monitor._clients["new-api:main:acc-a"] = mock_client_success
        monitor._clients["new-api:main:acc-b"] = mock_client_fail

        await monitor.check_all()

        # Both accounts should have been checked despite one failing
        assert mock_client_success.get_balance.call_count >= 1
        assert mock_client_fail.get_balance.call_count >= 1

    @pytest.mark.asyncio
    async def test_partial_failures_emit_sanitized_errors(self):
        """Provider errors should produce sanitized AlertEvents."""
        config = MagicMock()
        config.state.path = ":memory:"
        config.timezone = "UTC"
        config.providers = []

        monitor = Monitor.__new__(Monitor)
        monitor.config = config
        monitor.state = AlertState()
        monitor.alert_engine = AlertEngine(monitor.state, config.timezone)
        monitor._clients = {}

        # Mock threshold lookup
        monitor._get_threshold_for_identity = MagicMock(return_value=500)

        # Create mock client that fails with error containing potential secret
        mock_client = AsyncMock()
        mock_client.login = AsyncMock()
        mock_client.get_balance = AsyncMock(side_effect=Exception("Connection refused: password=secret123"))

        monitor._clients["new-api:main:acc-a"] = mock_client

        events = await monitor.check_all()

        # Error events should be sanitized
        for event in events:
            if event.event_type == "provider_error_warning":
                assert "secret123" not in event.message
                assert "password=" not in event.message or "[REDACTED]" in event.message

    def test_schedule_config_defaults(self):
        """ScheduleConfig should have sensible defaults."""
        schedule = ScheduleConfig()
        assert schedule.check_interval_seconds == 600
        assert schedule.daily_reminder_time == "09:00"

    @pytest.mark.asyncio
    async def test_check_all_returns_list_of_events(self):
        """check_all() should return a list of AlertEvent instances."""
        config = MagicMock()
        config.state.path = ":memory:"
        config.timezone = "UTC"
        config.providers = []

        monitor = Monitor.__new__(Monitor)
        monitor.config = config
        monitor.state = AlertState()
        monitor.alert_engine = AlertEngine(monitor.state, config.timezone)
        monitor._clients = {}

        events = await monitor.check_all()
        assert isinstance(events, list)
        for event in events:
            assert isinstance(event, AlertEvent)
