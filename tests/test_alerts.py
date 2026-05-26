"""Comprehensive tests for alert engine and state persistence."""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pytest

# Ensure src is on path for imports
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from quota_bot.alerts import AlertEngine, AlertEvent
from quota_bot.state import AccountState, AlertState, load_state, save_state

# ---------------------------------------------------------------------------
# Helper utilities
# ---------------------------------------------------------------------------


def make_utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    """Construct a timezone-aware UTC datetime."""
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def clean_state_file(path: str) -> None:
    """Remove temp state file."""
    with contextlib.suppress(OSError):
        os.unlink(path)


# ---------------------------------------------------------------------------
# Test: first_low_crossing
# Scenario: balance drops below threshold for first time → emits low_crossing event
# ---------------------------------------------------------------------------


class TestFirstLowCrossing:
    def test_first_low_crossing(self) -> None:
        """Balance drops below threshold for first time → emits low_crossing event."""
        state = AlertState()
        engine = AlertEngine(state)

        events = engine.process_balance(
            identity_key="new-api:main:acc_a",
            balance=500000,
            threshold=1000000,
            now=make_utc(2026, 5, 27, 10, 0),
        )

        assert len(events) == 1
        assert events[0].event_type == "low_crossing"
        assert events[0].identity_key == "new-api:main:acc_a"
        assert events[0].balance == 500000
        assert events[0].threshold == 1000000
        assert state.accounts["new-api:main:acc_a"].is_low is True


# ---------------------------------------------------------------------------
# Test: repeated_low_suppression
# Scenario: balance stays below threshold on second check → NO duplicate crossing event
# ---------------------------------------------------------------------------


class TestRepeatedLowSuppression:
    def test_repeated_low_suppression(self) -> None:
        """Balance stays below threshold on second check → NO duplicate crossing event."""
        state = AlertState()
        engine = AlertEngine(state)

        # First time: goes low
        events1 = engine.process_balance(
            identity_key="new-api:main:acc_a",
            balance=500000,
            threshold=1000000,
            now=make_utc(2026, 5, 27, 10, 0),
        )
        assert len(events1) == 1
        assert events1[0].event_type == "low_crossing"

        # Second time: still low - no new crossing event
        events2 = engine.process_balance(
            identity_key="new-api:main:acc_a",
            balance=400000,
            threshold=1000000,
            now=make_utc(2026, 5, 27, 11, 0),
        )
        assert len(events2) == 0


# ---------------------------------------------------------------------------
# Test: once_per_day_reminder
# Scenario: account is LOW, daily reminder time → emits daily_low_reminder
#          same day again → NO duplicate reminder
# ---------------------------------------------------------------------------


class TestOncePerDayReminder:
    def test_daily_reminder_emitted(self) -> None:
        """Account is LOW at daily reminder time → emits daily_low_reminder."""
        state = AlertState()
        engine = AlertEngine(state, timezone="UTC")

        # First bring it low
        engine.process_balance(
            identity_key="new-api:main:acc_a",
            balance=500000,
            threshold=1000000,
            now=make_utc(2026, 5, 27, 10, 0),
        )

        # At 09:00 next day, still low → daily reminder
        events = engine.process_balance(
            identity_key="new-api:main:acc_a",
            balance=500000,
            threshold=1000000,
            now=make_utc(2026, 5, 28, 9, 0),  # 09:00 UTC
        )

        assert len(events) == 1
        assert events[0].event_type == "daily_low_reminder"

    def test_no_duplicate_reminder_same_day(self) -> None:
        """Same day again → NO duplicate reminder."""
        state = AlertState()
        engine = AlertEngine(state, timezone="UTC")

        # First bring it low at 10:00
        engine.process_balance(
            identity_key="new-api:main:acc_a",
            balance=500000,
            threshold=1000000,
            now=make_utc(2026, 5, 27, 10, 0),
        )

        # At 14:00 same day, still low → no daily reminder (not 09:00)
        events1 = engine.process_balance(
            identity_key="new-api:main:acc_a",
            balance=500000,
            threshold=1000000,
            now=make_utc(2026, 5, 27, 14, 0),
        )
        assert len(events1) == 0

        # At 09:00 next day → daily reminder
        events2 = engine.process_balance(
            identity_key="new-api:main:acc_a",
            balance=500000,
            threshold=1000000,
            now=make_utc(2026, 5, 28, 9, 0),
        )
        assert len(events2) == 1
        assert events2[0].event_type == "daily_low_reminder"

        # At 09:01 same day → no duplicate
        events3 = engine.process_balance(
            identity_key="new-api:main:acc_a",
            balance=500000,
            threshold=1000000,
            now=make_utc(2026, 5, 28, 9, 1),
        )
        assert len(events3) == 0


# ---------------------------------------------------------------------------
# Test: recovery_notification
# Scenario: was LOW, balance rises above threshold → emits recovered event
# ---------------------------------------------------------------------------


class TestRecoveryNotification:
    def test_recovery_notification(self) -> None:
        """Was LOW, balance rises above threshold → emits recovered event."""
        state = AlertState()
        engine = AlertEngine(state)

        # First go low
        engine.process_balance(
            identity_key="new-api:main:acc_a",
            balance=500000,
            threshold=1000000,
            now=make_utc(2026, 5, 27, 10, 0),
        )

        # Now recover
        events = engine.process_balance(
            identity_key="new-api:main:acc_a",
            balance=1500000,
            threshold=1000000,
            now=make_utc(2026, 5, 27, 12, 0),
        )

        assert len(events) == 1
        assert events[0].event_type == "recovered"
        assert events[0].balance == 1500000
        assert state.accounts["new-api:main:acc_a"].is_low is False


# ---------------------------------------------------------------------------
# Test: recovery_resets_next_low_alert
# Scenario: LOW → alert → still LOW → no alert → recovered → recovery event
#           → LOW again → NEW low crossing alert (eligibility reset by recovery)
# ---------------------------------------------------------------------------


class TestRecoveryResetsNextLowAlert:
    def test_recovery_resets_next_low_alert(self) -> None:
        """Recovery resets eligibility so next low crossing emits new alert."""
        state = AlertState()
        engine = AlertEngine(state)

        # 1. Go low
        events1 = engine.process_balance(
            identity_key="new-api:main:acc_a",
            balance=500000,
            threshold=1000000,
            now=make_utc(2026, 5, 27, 10, 0),
        )
        assert len(events1) == 1
        assert events1[0].event_type == "low_crossing"

        # 2. Still low - no alert
        events2 = engine.process_balance(
            identity_key="new-api:main:acc_a",
            balance=400000,
            threshold=1000000,
            now=make_utc(2026, 5, 27, 11, 0),
        )
        assert len(events2) == 0

        # 3. Recover
        events3 = engine.process_balance(
            identity_key="new-api:main:acc_a",
            balance=1500000,
            threshold=1000000,
            now=make_utc(2026, 5, 27, 12, 0),
        )
        assert len(events3) == 1
        assert events3[0].event_type == "recovered"

        # 4. Go low again - should emit NEW crossing alert
        events4 = engine.process_balance(
            identity_key="new-api:main:acc_a",
            balance=300000,
            threshold=1000000,
            now=make_utc(2026, 5, 27, 14, 0),
        )
        assert len(events4) == 1
        assert events4[0].event_type == "low_crossing"


# ---------------------------------------------------------------------------
# Test: low_crossing_persists_across_restart
# Scenario: First engine instance emits one alert; second engine instance
#           reading same state file emits NO duplicate crossing alert
# ---------------------------------------------------------------------------


class TestLowCrossingPersistsAcrossRestart:
    def test_low_crossing_no_duplicate_on_restart(self) -> None:
        """Low crossing persists across restart - no duplicate alert."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            state_path = f.name

        try:
            # First engine instance - goes low and saves state
            state1 = AlertState()
            engine1 = AlertEngine(state1)

            events1 = engine1.process_balance(
                identity_key="new-api:main:acc_a",
                balance=500000,
                threshold=1000000,
                now=make_utc(2026, 5, 27, 10, 0),
            )
            assert len(events1) == 1
            assert events1[0].event_type == "low_crossing"

            save_state(engine1.state, state_path)

            # Second engine instance - loads state and processes same balance
            state2 = load_state(state_path)
            engine2 = AlertEngine(state2)

            events2 = engine2.process_balance(
                identity_key="new-api:main:acc_a",
                balance=500000,
                threshold=1000000,
                now=make_utc(2026, 5, 27, 11, 0),
            )
            # Should NOT emit another low_crossing - dedup works across restarts
            assert len(events2) == 0
        finally:
            clean_state_file(state_path)


# ---------------------------------------------------------------------------
# Test: partial_provider_failure
# Scenario: one provider fails, others succeed; failed provider gets error
#           tracking, others get normal balance processing
# ---------------------------------------------------------------------------


class TestPartialProviderFailure:
    def test_partial_provider_failure(self) -> None:
        """One provider fails, others succeed - proper tracking."""
        state = AlertState()
        engine = AlertEngine(state)

        # Two accounts, one fails, one succeeds
        events_fail = engine.process_error(
            identity_key="new-api:main:acc_a",
            error_message="Connection refused",
            now=make_utc(2026, 5, 27, 10, 0),
        )
        assert len(events_fail) == 0
        assert state.accounts["new-api:main:acc_a"].consecutive_failures == 1

        events_success = engine.process_balance(
            identity_key="new-api:main:acc_b",
            balance=1500000,
            threshold=1000000,
            now=make_utc(2026, 5, 27, 10, 0),
        )
        # acc_b was never low, so no events (no crossing, no recovery)
        assert len(events_success) == 0
        assert state.accounts["new-api:main:acc_b"].consecutive_failures == 0


# ---------------------------------------------------------------------------
# Test: no_usd_conversion_for_new_api_threshold
# Scenario: raw quota 500000, threshold 1000000 → crossing event uses raw
#           numbers, NOT USD conversion
# ---------------------------------------------------------------------------


class TestNoUsdConversionForNewApiThreshold:
    def test_no_usd_conversion(self) -> None:
        """Raw quota comparison - no USD conversion."""
        state = AlertState()
        engine = AlertEngine(state)

        # Balance 500000 <= threshold 1000000 → LOW CROSSING
        # This proves we're comparing raw values, not USD conversion
        events = engine.process_balance(
            identity_key="new-api:main:acc_a",
            balance=500000,
            threshold=1000000,
            now=make_utc(2026, 5, 27, 10, 0),
        )

        assert len(events) == 1
        assert events[0].event_type == "low_crossing"
        assert events[0].balance == 500000
        assert events[0].threshold == 1000000
        # If USD conversion was applied, 500000 quota would become ~$0.50
        # and would NOT be below 1000000 threshold


# ---------------------------------------------------------------------------
# Test: consecutive_failure_warning
# Scenario: 3 consecutive failures → provider_error_warning emitted;
#           4th failure → NO duplicate warning; success resets count
# ---------------------------------------------------------------------------


class TestConsecutiveFailureWarning:
    def test_third_failure_emits_warning(self) -> None:
        """3 consecutive failures → provider_error_warning emitted."""
        state = AlertState()
        engine = AlertEngine(state)

        # 1st failure
        events1 = engine.process_error(
            identity_key="new-api:main:acc_a",
            error_message="Connection timeout",
            now=make_utc(2026, 5, 27, 10, 0),
        )
        assert len(events1) == 0
        assert state.accounts["new-api:main:acc_a"].consecutive_failures == 1

        # 2nd failure
        events2 = engine.process_error(
            identity_key="new-api:main:acc_a",
            error_message="Connection timeout",
            now=make_utc(2026, 5, 27, 10, 1),
        )
        assert len(events2) == 0
        assert state.accounts["new-api:main:acc_a"].consecutive_failures == 2

        # 3rd failure - warning emitted
        events3 = engine.process_error(
            identity_key="new-api:main:acc_a",
            error_message="Connection timeout",
            now=make_utc(2026, 5, 27, 10, 2),
        )
        assert len(events3) == 1
        assert events3[0].event_type == "provider_error_warning"
        assert state.accounts["new-api:main:acc_a"].consecutive_failures == 3

    def test_fourth_failure_no_duplicate_warning(self) -> None:
        """4th failure → NO duplicate warning."""
        state = AlertState()
        engine = AlertEngine(state)

        # Get to 3 failures
        engine.process_error(
            identity_key="new-api:main:acc_a",
            error_message="Connection timeout",
            now=make_utc(2026, 5, 27, 10, 0),
        )
        engine.process_error(
            identity_key="new-api:main:acc_a",
            error_message="Connection timeout",
            now=make_utc(2026, 5, 27, 10, 1),
        )
        engine.process_error(
            identity_key="new-api:main:acc_a",
            error_message="Connection timeout",
            now=make_utc(2026, 5, 27, 10, 2),
        )

        # 4th failure - no new warning
        events4 = engine.process_error(
            identity_key="new-api:main:acc_a",
            error_message="Connection timeout",
            now=make_utc(2026, 5, 27, 10, 3),
        )
        assert len(events4) == 0
        assert state.accounts["new-api:main:acc_a"].consecutive_failures == 4

    def test_success_resets_failure_count(self) -> None:
        """Success resets consecutive failure count."""
        state = AlertState()
        engine = AlertEngine(state)

        # 3 failures to trigger warning
        engine.process_error(
            identity_key="new-api:main:acc_a",
            error_message="Connection timeout",
            now=make_utc(2026, 5, 27, 10, 0),
        )
        engine.process_error(
            identity_key="new-api:main:acc_a",
            error_message="Connection timeout",
            now=make_utc(2026, 5, 27, 10, 1),
        )
        events3 = engine.process_error(
            identity_key="new-api:main:acc_a",
            error_message="Connection timeout",
            now=make_utc(2026, 5, 27, 10, 2),
        )
        assert len(events3) == 1  # Warning emitted

        # Success resets count
        engine.process_balance(
            identity_key="new-api:main:acc_a",
            balance=1500000,
            threshold=1000000,
            now=make_utc(2026, 5, 27, 10, 3),
        )
        assert state.accounts["new-api:main:acc_a"].consecutive_failures == 0

        # New failure streak starts from 0
        events_new = engine.process_error(
            identity_key="new-api:main:acc_a",
            error_message="New error",
            now=make_utc(2026, 5, 27, 10, 4),
        )
        assert len(events_new) == 0  # Only 1st failure
        assert state.accounts["new-api:main:acc_a"].consecutive_failures == 1


# ---------------------------------------------------------------------------
# Test: corrupt_state_file_rejected
# Scenario: invalid JSON in state file → ValueError raised, file NOT overwritten
# ---------------------------------------------------------------------------


class TestCorruptStateFileRejected:
    def test_corrupt_state_file_raises_value_error(self) -> None:
        """Invalid JSON in state file → ValueError raised, file NOT overwritten."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            f.write("{ invalid json }")
            f.flush()
            state_path = f.name

        try:
            # Should raise ValueError with clear error
            with pytest.raises(ValueError, match="invalid JSON"):
                load_state(state_path)

            # Verify file content is unchanged
            with open(state_path) as f:
                content = f.read()
            assert content == "{ invalid json }"
        finally:
            clean_state_file(state_path)

    def test_invalid_schema_raises_value_error(self) -> None:
        """Invalid schema in state file → ValueError raised, file NOT overwritten."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump({"accounts": "not_a_dict"}, f)
            f.flush()
            state_path = f.name

        try:
            # Should raise ValueError with schema error
            with pytest.raises(ValueError, match="invalid schema"):
                load_state(state_path)

            # Verify file content is unchanged
            with open(state_path) as f:
                content = f.read()
            assert "not_a_dict" in content
        finally:
            clean_state_file(state_path)


# ---------------------------------------------------------------------------
# Test: missing_state_file_creates_empty
# Scenario: state file doesn't exist → empty AlertState returned (no error)
# ---------------------------------------------------------------------------


class TestMissingStateFileCreatesEmpty:
    def test_missing_state_file_returns_empty_state(self) -> None:
        """State file doesn't exist → empty AlertState returned."""
        state = load_state("/nonexistent/path/to/state.json")
        assert state.accounts == {}
        assert state.last_check_at is None


# ---------------------------------------------------------------------------
# Test: atomic_state_write
# Scenario: save_state uses atomic write pattern (write temp, rename)
# ---------------------------------------------------------------------------


class TestAtomicStateWrite:
    def test_atomic_state_write(self) -> None:
        """save_state uses atomic write pattern."""
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = os.path.join(tmpdir, "state.json")

            state = AlertState()
            state.accounts["test:acc"] = AccountState(is_low=True)

            # Save state
            save_state(state, state_path)

            # Verify file exists and is valid JSON
            assert os.path.exists(state_path)
            loaded = load_state(state_path)
            assert "test:acc" in loaded.accounts
            assert loaded.accounts["test:acc"].is_low is True

    def test_atomic_write_overwrites_existing(self) -> None:
        """Atomic write properly overwrites existing file."""
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = os.path.join(tmpdir, "state.json")

            # Create initial state
            state1 = AlertState()
            state1.accounts["acc1"] = AccountState(is_low=False)
            save_state(state1, state_path)

            # Overwrite with new state
            state2 = AlertState()
            state2.accounts["acc2"] = AccountState(is_low=True)
            save_state(state2, state_path)

            # Verify only new state exists
            loaded = load_state(state_path)
            assert "acc1" not in loaded.accounts
            assert "acc2" in loaded.accounts


# ---------------------------------------------------------------------------
# Additional tests for AlertEvent model validation
# ---------------------------------------------------------------------------


class TestAlertEventModel:
    def test_alert_event_all_fields(self) -> None:
        """AlertEvent model accepts all fields correctly."""
        event = AlertEvent(
            event_type="low_crossing",
            identity_key="new-api:main:acc",
            timestamp="2026-05-27T10:00:00+00:00",
            balance=500000,
            threshold=1000000,
            message="Balance 500000 dropped below threshold 1000000",
        )
        assert event.event_type == "low_crossing"
        assert event.balance == 500000

    def test_alert_event_optional_fields(self) -> None:
        """AlertEvent model works with optional fields None."""
        event = AlertEvent(
            event_type="provider_error_warning",
            identity_key="new-api:main:acc",
            timestamp="2026-05-27T10:00:00+00:00",
            message="Provider error: connection refused",
        )
        assert event.balance is None
        assert event.threshold is None


# ---------------------------------------------------------------------------
# Test: is_daily_reminder_time
# ---------------------------------------------------------------------------


class TestIsDailyReminderTime:
    def test_is_daily_reminder_time_true(self) -> None:
        """is_daily_reminder_time returns True at 09:00."""
        state = AlertState()
        engine = AlertEngine(state, timezone="UTC")

        assert engine.is_daily_reminder_time(make_utc(2026, 5, 27, 9, 0)) is True

    def test_is_daily_reminder_time_false(self) -> None:
        """is_daily_reminder_time returns False at other times."""
        state = AlertState()
        engine = AlertEngine(state, timezone="UTC")

        assert engine.is_daily_reminder_time(make_utc(2026, 5, 27, 8, 59)) is False
        assert engine.is_daily_reminder_time(make_utc(2026, 5, 27, 9, 1)) is False
        assert engine.is_daily_reminder_time(make_utc(2026, 5, 27, 10, 0)) is False


# ---------------------------------------------------------------------------
# Test: message_sanitization
# ---------------------------------------------------------------------------


class TestMessageSanitization:
    def test_error_message_sanitized(self) -> None:
        """Error messages are sanitized before emission."""
        state = AlertState()
        engine = AlertEngine(state)

        # Trigger 3 failures to get warning
        engine.process_error(
            identity_key="new-api:main:acc_a",
            error_message="Auth failed: token=super_secret_token_12345",
            now=make_utc(2026, 5, 27, 10, 0),
        )
        engine.process_error(
            identity_key="new-api:main:acc_a",
            error_message="Auth failed: token=super_secret_token_12345",
            now=make_utc(2026, 5, 27, 10, 1),
        )
        events = engine.process_error(
            identity_key="new-api:main:acc_a",
            error_message="Auth failed: token=super_secret_token_12345",
            now=make_utc(2026, 5, 27, 10, 2),
        )

        assert len(events) == 1
        # Token should be redacted
        assert "super_secret_token" not in events[0].message
        assert "[REDACTED]" in events[0].message
