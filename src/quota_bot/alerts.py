"""Alert engine for threshold comparison and event emission."""

from __future__ import annotations

import re
import zoneinfo
from datetime import datetime, time
from typing import Literal

from pydantic import BaseModel

from quota_bot.state import AccountState, AlertState


class AlertEvent(BaseModel):
    """An alert event emitted by the engine."""

    event_type: Literal["low_crossing", "daily_low_reminder", "recovered", "provider_error_warning"]
    identity_key: str  # e.g. "new-api:newapi-main:account-a"
    timestamp: str  # ISO timestamp
    balance: float | int | None = None  # current balance (None for error events)
    threshold: float | int | None = None  # configured threshold (None for error events)
    message: str  # human-readable sanitized message


def _sanitize_message(message: str) -> str:
    """Remove potential secrets from error messages."""
    # Redact things that look like tokens, passwords, API keys
    message = re.sub(r"[a-zA-Z0-9_.-]{20,}", "[REDACTED]", message)
    message = re.sub(r"password[=:\s]+\S+", "password=[REDACTED]", message, flags=re.IGNORECASE)
    message = re.sub(r"token[=:\s]+\S+", "token=[REDACTED]", message, flags=re.IGNORECASE)
    message = re.sub(r"key[=:\s]+\S+", "key=[REDACTED]", message, flags=re.IGNORECASE)
    return message


class AlertEngine:
    """Threshold engine that processes balance snapshots and emits alert events."""

    def __init__(self, state: AlertState, timezone: str | None = None):
        """Initialize the alert engine.

        Args:
            state: AlertState instance for persisting cross-run dedup state.
            timezone: IANA timezone string (e.g. "America/New_York") or None for system local.
        """
        self.state = state
        self.timezone = zoneinfo.ZoneInfo(timezone) if timezone else None

    def _now(self, now: datetime | None = None) -> datetime:
        """Get current time, optionally overridden for testing."""
        if now is not None:
            return now
        return datetime.now(tz=self.timezone)

    def _iso_timestamp(self, dt: datetime) -> str:
        """Return ISO timestamp string."""
        return dt.isoformat()

    def _date_string(self, dt: datetime) -> str:
        """Return YYYY-MM-DD date string."""
        return dt.strftime("%Y-%m-%d")

    def _get_or_create_account(self, identity_key: str) -> AccountState:
        """Get account state, creating if necessary."""
        if identity_key not in self.state.accounts:
            self.state.accounts[identity_key] = AccountState()
        return self.state.accounts[identity_key]

    def is_daily_reminder_time(self, now: datetime | None = None) -> bool:
        """Check if current time matches daily reminder time (09:00 in configured timezone).

        This is called by the scheduler to determine when to trigger daily reminders.

        Args:
            now: Optional datetime override for testing.

        Returns:
            True if current time is 09:00 in the configured timezone.
        """
        current = self._now(now)
        # Use configured timezone or system local
        tz = self.timezone
        if tz is None:
            tz = zoneinfo.ZoneInfo(datetime.now().astimezone().tzinfo.key if datetime.now().tzinfo else "UTC")
        local_time = current.astimezone(tz).time()
        return local_time == time(9, 0)

    def process_balance(
        self,
        identity_key: str,
        balance: float | int,
        threshold: float | int,
        now: datetime | None = None,
    ) -> list[AlertEvent]:
        """Process a balance snapshot for one account.

        Comparison: balance <= threshold
        Events:
          - low_crossing: first time balance drops below threshold (was OK, now LOW)
          - daily_low_reminder: once per day when still LOW (at configured 09:00 time)
          - recovered: balance rises above threshold (was LOW, now OK)

        Dedup:
          - low_crossing: only ONE per crossing (suppress repeated alerts while still LOW)
          - daily_low_reminder: only ONE per calendar day
          - recovered: only ONE per recovery

        Args:
            identity_key: Unique identity key for the account.
            balance: Current balance value.
            threshold: Configured threshold to compare against.
            now: Optional datetime override for testing.

        Returns:
            List of AlertEvent instances.
        """
        current = self._now(now)
        account = self._get_or_create_account(identity_key)
        events: list[AlertEvent] = []

        # Reset consecutive failures on successful balance check
        account.consecutive_failures = 0

        is_low = balance <= threshold

        if is_low and not account.is_low:
            # Transition: OK -> LOW (first crossing)
            events.append(
                AlertEvent(
                    event_type="low_crossing",
                    identity_key=identity_key,
                    timestamp=self._iso_timestamp(current),
                    balance=balance,
                    threshold=threshold,
                    message=f"Balance {balance} dropped below threshold {threshold}",
                )
            )
            account.is_low = True
            account.last_low_alert_at = self._iso_timestamp(current)

        elif is_low and account.is_low:
            # Still LOW - no crossing event (dedup handled by is_low flag)

            # Check for daily reminder: only at configured 09:00 time, once per day
            today = self._date_string(current)
            if self.is_daily_reminder_time(now=current) and account.last_daily_reminder_date != today:
                events.append(
                    AlertEvent(
                        event_type="daily_low_reminder",
                        identity_key=identity_key,
                        timestamp=self._iso_timestamp(current),
                        balance=balance,
                        threshold=threshold,
                        message=f"Balance {balance} still below threshold {threshold}",
                    )
                )
                account.last_daily_reminder_date = today

        elif not is_low and account.is_low:
            # Transition: LOW -> OK (recovery)
            events.append(
                AlertEvent(
                    event_type="recovered",
                    identity_key=identity_key,
                    timestamp=self._iso_timestamp(current),
                    balance=balance,
                    threshold=threshold,
                    message=f"Balance {balance} recovered above threshold {threshold}",
                )
            )
            account.is_low = False
            account.last_recovery_at = self._iso_timestamp(current)

        # Update last check time
        self.state.last_check_at = self._iso_timestamp(current)

        return events

    def process_error(
        self,
        identity_key: str,
        error_message: str,
        now: datetime | None = None,
    ) -> list[AlertEvent]:
        """Process a provider error for one account.

        Events:
          - provider_error_warning: emitted after consecutive_failures >= 3
          - Reset consecutive_failures on successful balance check

        Dedup: only warn once per consecutive failure streak

        Args:
            identity_key: Unique identity key for the account.
            error_message: Error message from provider (will be sanitized).
            now: Optional datetime override for testing.

        Returns:
            List of AlertEvent instances.
        """
        current = self._now(now)
        account = self._get_or_create_account(identity_key)
        events: list[AlertEvent] = []

        account.consecutive_failures += 1

        # Emit warning on exactly 3rd failure (not on every failure >= 3)
        if account.consecutive_failures == 3:
            sanitized = _sanitize_message(error_message)
            events.append(
                AlertEvent(
                    event_type="provider_error_warning",
                    identity_key=identity_key,
                    timestamp=self._iso_timestamp(current),
                    balance=None,
                    threshold=None,
                    message=f"Provider error: {sanitized}",
                )
            )

        # Update last check time
        self.state.last_check_at = self._iso_timestamp(current)

        return events
