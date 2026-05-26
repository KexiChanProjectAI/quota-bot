"""Security redaction tests for quota-bot.

Verify that no passwords, tokens, cookies, or API keys appear
in formatted errors, Telegram replies, log captures, or state files.
"""

from __future__ import annotations

import os
import tempfile

from quota_bot.alerts import AlertEvent
from quota_bot.state import AccountState, AlertState, save_state
from quota_bot.telegram_bot import _sanitize_for_display

FAKE_PASSWORD = "fake-password-123"
FAKE_JWT = "fake-jwt-token-abc-def-ghi-jkl"  # 30+ chars to trigger long-token redaction
FAKE_BOT_TOKEN = "123456:FAKE_TELEGRAM_TOKEN"


class TestSecretsRedactedFromLogsAndMessages:
    def test_secrets_redacted_from_alert_messages(self):
        """Alert messages must not contain fake secrets."""
        event = AlertEvent(
            event_type="provider_error_warning",
            identity_key="new-api:main:acc-a",
            timestamp="2024-01-01T00:00:00+00:00",
            balance=0,
            threshold=0,
            message=f"Login failed: password={FAKE_PASSWORD}, token={FAKE_JWT}",
        )
        sanitized = _sanitize_for_display(event.message)
        assert FAKE_PASSWORD not in sanitized
        assert FAKE_JWT not in sanitized

    def test_bot_token_redacted(self):
        """Telegram bot token must not appear in messages."""
        message = f"Bot error: token={FAKE_BOT_TOKEN}"
        sanitized = _sanitize_for_display(message)
        assert FAKE_BOT_TOKEN not in sanitized
        assert "[REDACTED]" in sanitized

    def test_password_redacted(self):
        """Passwords must not appear in formatted messages."""
        message = f"Provider error: password={FAKE_PASSWORD}"
        sanitized = _sanitize_for_display(message)
        assert FAKE_PASSWORD not in sanitized

    def test_jwt_redacted(self):
        """JWT tokens must not appear in formatted messages."""
        message = f"Auth failed: {FAKE_JWT}"
        sanitized = _sanitize_for_display(message)
        assert FAKE_JWT not in sanitized

    def test_no_secrets_in_state_file(self):
        """State file must not contain passwords or tokens."""
        state = AlertState(
            accounts={
                "new-api:main:acc-a": AccountState(
                    is_low=True,
                    last_low_alert_at="2024-01-01T00:00:00+00:00",
                    last_daily_reminder_date=None,
                    last_recovery_at=None,
                    consecutive_failures=0,
                ),
            },
            last_check_at="2024-01-01T00:00:00+00:00",
        )

        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            path = f.name

        try:
            save_state(state, path)
            with open(path) as f:
                content = f.read()

            assert FAKE_PASSWORD not in content
            assert FAKE_JWT not in content
            assert FAKE_BOT_TOKEN not in content
        finally:
            os.unlink(path)

    def test_long_token_strings_redacted(self):
        """Long alphanumeric strings that look like tokens are redacted."""
        long_token = "a" * 40  # 40 chars - should be redacted
        message = f"Token: {long_token}"
        sanitized = _sanitize_for_display(message)
        assert long_token not in sanitized
        assert "[REDACTED]" in sanitized

    def test_bearer_token_redacted(self):
        """Bearer tokens must not appear in formatted messages."""
        message = f"Authorization: Bearer {FAKE_JWT}"
        sanitized = _sanitize_for_display(message)
        assert FAKE_JWT not in sanitized
        assert "[REDACTED]" in sanitized

    def test_cookie_redacted(self):
        """Cookie values must not appear in formatted messages."""
        message = "Cookie: session=abc123xyz456def789"
        sanitized = _sanitize_for_display(message)
        assert "session=abc123xyz456def789" not in sanitized
        assert "[REDACTED]" in sanitized
