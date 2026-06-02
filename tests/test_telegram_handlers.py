"""Comprehensive tests for Telegram bot handlers."""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

# Ensure src is on path for imports
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from quota_bot.alerts import AlertEvent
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
from quota_bot.state import AccountState, AlertState
from quota_bot.telegram_bot import QuotaBot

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


def create_mock_update(chat_id: int, message_text: str = "") -> MagicMock:
    """Create a mock Telegram Update object."""
    mock_update = MagicMock()
    mock_update.effective_chat = MagicMock()
    mock_update.effective_chat.id = chat_id
    mock_update.effective_message = MagicMock()
    mock_update.message = MagicMock()
    mock_update.message.reply_text = AsyncMock()
    mock_update.message.text = message_text
    return mock_update


def create_mock_context(args: list[str] | None = None) -> MagicMock:
    """Create a mock Telegram Context object."""
    mock_context = MagicMock()
    mock_context.args = args or []
    return mock_context


def create_mock_monitor(
    config: AppConfig,
    balances: dict[str, float | int],
    errors: dict[str, Exception] | None = None,
) -> MagicMock:
    """Create a mock Monitor with specified balances."""
    mock_monitor = MagicMock()
    mock_monitor.config = config
    mock_monitor.state = AlertState()
    mock_monitor._clients = {}

    errors = errors or {}

    for identity_key, balance in balances.items():
        mock_client = MagicMock()
        mock_client.login = AsyncMock()
        mock_client.get_balance = AsyncMock(return_value=balance)

        # Add get_display_balance for new-api clients
        if identity_key.startswith("new-api:"):
            mock_client.get_display_balance = AsyncMock(side_effect=lambda q: q / 500000.0)

        if identity_key in errors:
            mock_client.login = AsyncMock(side_effect=errors[identity_key])
            mock_client.get_balance = AsyncMock(side_effect=errors[identity_key])

        mock_monitor._clients[identity_key] = mock_client

    # Add threshold helper
    def get_threshold(identity_key: str) -> float | int:
        for provider in config.providers:
            for account in provider.accounts:
                if provider.identity_key(account.account_name) == identity_key and isinstance(
                    account, (NewApiAccountConfig, Sub2ApiAccountConfig)
                ):
                    return account.threshold
        raise ValueError(f"Unknown identity key: {identity_key}")

    mock_monitor._get_threshold_for_identity = get_threshold

    return mock_monitor


# ---------------------------------------------------------------------------
# Test: balances_from_allowed_chat
# Scenario: /balances from allowed_chat_id → returns formatted balances
# ---------------------------------------------------------------------------


class TestBalancesFromAllowedChat:
    async def test_balances_returns_formatted_balances(self) -> None:
        """Verify /balances from allowed chat returns formatted balance for all accounts."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc-a", "threshold": 1000000, "instance_name": "newapi-main"},
            ],
            sub2api_accounts=[
                {"account_name": "acc-d", "threshold": 10.0, "instance_name": "sub2api-us"},
            ],
        )

        balances = {
            "new-api:newapi-main:acc-a": 500000,  # LOW (500000 <= 1000000)
            "sub2api:sub2api-us:acc-d": 12.34,  # OK (12.34 > 10.0)
        }

        monitor = create_mock_monitor(config, balances)

        bot = QuotaBot(config, monitor)

        update = create_mock_update(
            chat_id=config.telegram.allowed_chat_id,
            message_text="/balances",
        )
        context = create_mock_context()

        await bot.balances_command(update, context)

        # Verify reply was called
        update.message.reply_text.assert_called_once()
        reply_text = update.message.reply_text.call_args[0][0]

        # Check that response contains both accounts
        assert "new-api:newapi-main:acc-a" in reply_text
        assert "sub2api:sub2api-us:acc-d" in reply_text

        # Check that LOW status is indicated
        assert "🔴" in reply_text  # new-api account is LOW
        assert "🟢" in reply_text  # sub2api account is OK

        # Check sub2api shows USD format
        assert "$12.34 USD" in reply_text


# ---------------------------------------------------------------------------
# Test: balance_specific_account
# Scenario: /balance newapi-main account-a → returns balance for that account
# ---------------------------------------------------------------------------


class TestBalanceSpecificAccount:
    async def test_balance_returns_specific_account(self) -> None:
        """Verify /balance shows balance for specified account."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "account-a", "threshold": 1000000, "instance_name": "newapi-main"},
            ],
        )

        balances = {
            "new-api:newapi-main:account-a": 500000,  # LOW
        }

        monitor = create_mock_monitor(config, balances)

        bot = QuotaBot(config, monitor)

        update = create_mock_update(
            chat_id=config.telegram.allowed_chat_id,
            message_text="/balance newapi-main account-a",
        )
        context = create_mock_context(args=["newapi-main", "account-a"])

        await bot.balance_command(update, context)

        # Verify reply was called
        update.message.reply_text.assert_called_once()
        reply_text = update.message.reply_text.call_args[0][0]

        # Check that response contains the account identity
        assert "new-api:newapi-main:account-a" in reply_text

        # Check for LOW status indicator
        assert "🔴" in reply_text
        assert "LOW" in reply_text

        # Check for USD display (unified format)
        assert "$1.00 USD" in reply_text  # 500000 / 500000 = $1.00
        assert "$2.00 USD" in reply_text  # 1000000 / 500000 = $2.00


# ---------------------------------------------------------------------------
# Test: denied_chat
# Scenario: /balances from different chat_id → "⛔ Unauthorized"
# ---------------------------------------------------------------------------


class TestDeniedChat:
    async def test_unauthorized_chat_gets_denied(self) -> None:
        """Verify /balances from unauthorized chat returns '⛔ Unauthorized'."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc-a", "threshold": 1000000},
            ],
        )

        balances = {"new-api:main:acc-a": 500000}
        monitor = create_mock_monitor(config, balances)

        bot = QuotaBot(config, monitor)

        # Update from DIFFERENT chat_id (not allowed_chat_id)
        update = create_mock_update(
            chat_id=-9999999999,  # Different from allowed_chat_id
            message_text="/balances",
        )
        context = create_mock_context()

        await bot.balances_command(update, context)

        # Verify reply was called with unauthorized message
        update.message.reply_text.assert_called_once()
        reply_text = update.message.reply_text.call_args[0][0]

        assert "⛔ Unauthorized" in reply_text


# ---------------------------------------------------------------------------
# Test: status_with_stale_provider
# Scenario: /status when some accounts have errors → shows error accounts
# ---------------------------------------------------------------------------


class TestStatusWithStaleProvider:
    async def test_status_shows_error_accounts(self) -> None:
        """Verify /status shows accounts with consecutive failures as ERROR."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc-a", "threshold": 1000000},
                {"account_name": "acc-b", "threshold": 1000000},
            ],
        )

        # Create mock monitor with manual client setup
        mock_monitor = MagicMock()
        mock_monitor.config = config
        mock_monitor.state = AlertState()
        mock_monitor._clients = {}

        # acc-a: working client
        mock_client_a = MagicMock()
        mock_client_a.login = AsyncMock()
        mock_client_a.get_balance = AsyncMock(return_value=500000)
        mock_client_a.get_display_balance = AsyncMock(side_effect=lambda q: q / 500000.0)
        mock_monitor._clients["new-api:main:acc-a"] = mock_client_a

        # acc-b: client that raises error
        mock_client_b = MagicMock()
        mock_client_b.login = AsyncMock(side_effect=Exception("Connection refused"))
        mock_client_b.get_balance = AsyncMock(side_effect=Exception("Connection refused"))
        mock_monitor._clients["new-api:main:acc-b"] = mock_client_b

        mock_monitor._get_threshold_for_identity = lambda k: 1000000

        # Set up state with consecutive failures for acc-b
        mock_monitor.state.accounts["new-api:main:acc-b"] = AccountState(
            is_low=True,
            consecutive_failures=3,
        )
        mock_monitor.state.accounts["new-api:main:acc-a"] = AccountState(
            is_low=True,
            consecutive_failures=0,
        )
        mock_monitor.state.last_check_at = "2024-01-15T10:30:00+00:00"

        bot = QuotaBot(config, mock_monitor)

        update = create_mock_update(
            chat_id=config.telegram.allowed_chat_id,
            message_text="/status",
        )
        context = create_mock_context()

        await bot.status_command(update, context)

        update.message.reply_text.assert_called_once()
        reply_text = update.message.reply_text.call_args[0][0]

        assert "ERROR" in reply_text
        assert "3 failures" in reply_text


# ---------------------------------------------------------------------------
# Test: help_command
# Scenario: /help → returns help text
# ---------------------------------------------------------------------------


class TestHelpCommand:
    async def test_help_returns_help_text(self) -> None:
        """Verify /help returns the help message."""
        config = create_test_config()

        monitor = MagicMock()
        bot = QuotaBot(config, monitor)

        update = create_mock_update(
            chat_id=config.telegram.allowed_chat_id,
            message_text="/help",
        )
        context = create_mock_context()

        await bot.help_command(update, context)

        # Verify reply was called
        update.message.reply_text.assert_called_once()
        reply_text = update.message.reply_text.call_args[0][0]

        # Check help text content
        assert "Quota Monitor Bot" in reply_text
        assert "/balance" in reply_text
        assert "/balances" in reply_text
        assert "/status" in reply_text
        assert "/help" in reply_text


# ---------------------------------------------------------------------------
# Test: alert_formatting_low_crossing
# Scenario: send_alert with low_crossing event → formatted Telegram message
# ---------------------------------------------------------------------------


class TestAlertFormattingLowCrossing:
    async def test_low_crossing_alert_format(self) -> None:
        """Verify low_crossing alert is formatted correctly."""
        config = create_test_config()

        monitor = MagicMock()
        bot = QuotaBot(config, monitor)

        # Create mock application
        mock_app = MagicMock()
        mock_app.bot.send_message = AsyncMock()
        bot._app = mock_app

        event = AlertEvent(
            event_type="low_crossing",
            identity_key="new-api:main:acc-a",
            timestamp="2024-01-15T10:30:00+00:00",
            balance=500000,
            threshold=1000000,
            message="Balance 500000 dropped below threshold 1000000",
        )

        await bot.send_alert(chat_id=config.telegram.allowed_chat_id, event=event)

        # Verify bot.send_message was called
        mock_app.bot.send_message.assert_called_once()
        message_text = mock_app.bot.send_message.call_args[1]["text"]

        # Check alert formatting
        assert "⚠️ Low Balance Alert" in message_text
        assert "new-api:main:acc-a" in message_text
        # New-api balances now show with quota formatting
        assert "quota" in message_text
        assert "dropped below threshold" in message_text


# ---------------------------------------------------------------------------
# Test: alert_formatting_recovered
# Scenario: send_alert with recovered event → formatted recovery message
# ---------------------------------------------------------------------------


class TestAlertFormattingRecovered:
    async def test_recovered_alert_format(self) -> None:
        """Verify recovered alert is formatted correctly."""
        config = create_test_config()

        monitor = MagicMock()
        bot = QuotaBot(config, monitor)

        # Create mock application
        mock_app = MagicMock()
        mock_app.bot.send_message = AsyncMock()
        bot._app = mock_app

        event = AlertEvent(
            event_type="recovered",
            identity_key="sub2api:us:acc-d",
            timestamp="2024-01-15T10:30:00+00:00",
            balance=15.50,
            threshold=10.0,
            message="Balance 15.50 recovered above threshold 10.0",
        )

        await bot.send_alert(chat_id=config.telegram.allowed_chat_id, event=event)

        # Verify bot.send_message was called
        mock_app.bot.send_message.assert_called_once()
        message_text = mock_app.bot.send_message.call_args[1]["text"]

        # Check alert formatting
        assert "✅ Balance Recovered" in message_text
        assert "sub2api:us:acc-d" in message_text
        assert "15.5" in message_text
        assert "10.0" in message_text
        assert "recovered above threshold" in message_text


# ---------------------------------------------------------------------------
# Test: alert_formatting_error_warning
# Scenario: send_alert with provider_error_warning → formatted error message, NO secrets
# ---------------------------------------------------------------------------


class TestAlertFormattingErrorWarning:
    async def test_error_warning_sanitizes_secrets(self) -> None:
        """Verify provider_error_warning alert sanitizes secrets from message."""
        config = create_test_config()

        monitor = MagicMock()
        bot = QuotaBot(config, monitor)

        # Create mock application
        mock_app = MagicMock()
        mock_app.bot.send_message = AsyncMock()
        bot._app = mock_app

        # Event with secrets in message
        event = AlertEvent(
            event_type="provider_error_warning",
            identity_key="new-api:main:acc-a",
            timestamp="2024-01-15T10:30:00+00:00",
            balance=None,
            threshold=None,
            message="Provider error: Login failed: password=super_secret_password token=my_token_12345",
        )

        await bot.send_alert(chat_id=config.telegram.allowed_chat_id, event=event)

        # Verify bot.send_message was called
        mock_app.bot.send_message.assert_called_once()
        message_text = mock_app.bot.send_message.call_args[1]["text"]

        # Check alert formatting
        assert "❌ Provider Error" in message_text
        assert "new-api:main:acc-a" in message_text

        # Verify secrets are NOT in the message
        assert "super_secret_password" not in message_text
        assert "my_token_12345" not in message_text

        # Verify redaction markers ARE in the message
        assert "[REDACTED]" in message_text


# ---------------------------------------------------------------------------
# Test: no_secrets_in_messages
# Scenario: Verify no fake passwords/tokens appear in any formatted message
# ---------------------------------------------------------------------------


class TestNoSecretsInMessages:
    async def test_balance_command_hides_secrets(self) -> None:
        """Verify /balance command doesn't leak secrets in error messages."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc-a", "threshold": 1000000},
            ],
        )

        # Create monitor that raises error with secret
        mock_monitor = MagicMock()
        mock_monitor.config = config
        mock_monitor.state = AlertState()

        mock_client = MagicMock()
        mock_client.login = AsyncMock(
            side_effect=Exception("Login failed: password=my_super_secret token=abc123xyz789")
        )
        mock_client.get_balance = AsyncMock()
        mock_monitor._clients = {"new-api:main:acc-a": mock_client}

        def get_threshold(identity_key: str) -> float | int:
            return 1000000

        mock_monitor._get_threshold_for_identity = get_threshold

        bot = QuotaBot(config, mock_monitor)

        update = create_mock_update(
            chat_id=config.telegram.allowed_chat_id,
            message_text="/balance main acc-a",
        )
        context = create_mock_context(args=["main", "acc-a"])

        await bot.balance_command(update, context)

        # Verify reply was called
        update.message.reply_text.assert_called_once()
        reply_text = update.message.reply_text.call_args[0][0]

        # Verify secrets are NOT in the message
        assert "my_super_secret" not in reply_text
        assert "abc123xyz789" not in reply_text
        assert "[REDACTED]" in reply_text

    async def test_balances_command_hides_secrets(self) -> None:
        """Verify /balances command doesn't leak secrets in error messages."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc-a", "threshold": 1000000},
            ],
        )

        # Create monitor that raises error with secret
        mock_monitor = MagicMock()
        mock_monitor.config = config
        mock_monitor.state = AlertState()

        mock_client = MagicMock()
        mock_client.login = AsyncMock(
            side_effect=Exception("API Error: key=sk-secret-api-key-12345 cookie=session=abc123")
        )
        mock_client.get_balance = AsyncMock()
        mock_monitor._clients = {"new-api:main:acc-a": mock_client}

        def get_threshold(identity_key: str) -> float | int:
            return 1000000

        mock_monitor._get_threshold_for_identity = get_threshold

        bot = QuotaBot(config, mock_monitor)

        update = create_mock_update(
            chat_id=config.telegram.allowed_chat_id,
            message_text="/balances",
        )
        context = create_mock_context()

        await bot.balances_command(update, context)

        # Verify reply was called
        update.message.reply_text.assert_called_once()
        reply_text = update.message.reply_text.call_args[0][0]

        # Verify secrets are NOT in the message
        assert "sk-secret-api-key-12345" not in reply_text
        assert "session=abc123" not in reply_text
        assert "[REDACTED]" in reply_text

    async def test_alert_message_hides_long_tokens(self) -> None:
        """Verify alert messages redact long token-like strings."""
        config = create_test_config()

        monitor = MagicMock()
        bot = QuotaBot(config, monitor)

        # Create mock application
        mock_app = MagicMock()
        mock_app.bot.send_message = AsyncMock()
        bot._app = mock_app

        # Event with long token-like string (should be redacted by pattern)
        event = AlertEvent(
            event_type="provider_error_warning",
            identity_key="new-api:main:acc-a",
            timestamp="2024-01-15T10:30:00+00:00",
            balance=None,
            threshold=None,
            message="Error: connection refused to server at https://api.example.com with token abcdefghij1234567890ABCDEFGH",
        )

        await bot.send_alert(chat_id=config.telegram.allowed_chat_id, event=event)

        mock_app.bot.send_message.assert_called_once()
        message_text = mock_app.bot.send_message.call_args[1]["text"]

        # Long token should be redacted
        assert "abcdefghij1234567890ABCDEFGH" not in message_text
        assert "[REDACTED]" in message_text


# ---------------------------------------------------------------------------
# Test: help_command_unauthorized
# ---------------------------------------------------------------------------


class TestHelpCommandUnauthorized:
    async def test_help_from_unauthorized_chat(self) -> None:
        """Verify /help from unauthorized chat returns '⛔ Unauthorized'."""
        config = create_test_config()

        monitor = MagicMock()
        bot = QuotaBot(config, monitor)

        # Update from unauthorized chat
        update = create_mock_update(
            chat_id=-9999999999,  # Different from allowed_chat_id
            message_text="/help",
        )
        context = create_mock_context()

        await bot.help_command(update, context)

        # Verify reply was called with unauthorized message
        update.message.reply_text.assert_called_once()
        reply_text = update.message.reply_text.call_args[0][0]

        assert "⛔ Unauthorized" in reply_text


# ---------------------------------------------------------------------------
# Test: balance_command_usage
# ---------------------------------------------------------------------------


class TestBalanceCommandUsage:
    async def test_balance_without_args_shows_usage(self) -> None:
        """Verify /balance without arguments shows usage instructions."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc-a", "threshold": 1000000},
            ],
        )

        balances = {"new-api:main:acc-a": 500000}
        monitor = create_mock_monitor(config, balances)

        bot = QuotaBot(config, monitor)

        update = create_mock_update(
            chat_id=config.telegram.allowed_chat_id,
            message_text="/balance",
        )
        # No args provided
        context = create_mock_context(args=[])

        await bot.balance_command(update, context)

        update.message.reply_text.assert_called_once()
        reply_text = update.message.reply_text.call_args[0][0]

        assert "Usage:" in reply_text
        assert "/balance" in reply_text

    async def test_balance_unknown_instance_shows_error(self) -> None:
        """Verify /balance with unknown instance shows error."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc-a", "threshold": 1000000},
            ],
        )

        balances = {"new-api:main:acc-a": 500000}
        monitor = create_mock_monitor(config, balances)

        bot = QuotaBot(config, monitor)

        update = create_mock_update(
            chat_id=config.telegram.allowed_chat_id,
            message_text="/balance unknown-instance acc-a",
        )
        context = create_mock_context(args=["unknown-instance", "acc-a"])

        await bot.balance_command(update, context)

        update.message.reply_text.assert_called_once()
        reply_text = update.message.reply_text.call_args[0][0]

        assert "Unknown instance" in reply_text
        assert "unknown-instance" in reply_text


# ---------------------------------------------------------------------------
# Test: status_command_all_ok
# ---------------------------------------------------------------------------


class TestStatusCommandAllOk:
    async def test_status_all_ok_shows_success(self) -> None:
        """Verify /status shows all OK when all accounts are healthy."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc-a", "threshold": 1000000},
            ],
        )

        # Account is OK (balance > threshold)
        balances = {"new-api:main:acc-a": 1500000}
        monitor = create_mock_monitor(config, balances)
        monitor.state.last_check_at = "2024-01-15T10:30:00+00:00"

        bot = QuotaBot(config, monitor)

        update = create_mock_update(
            chat_id=config.telegram.allowed_chat_id,
            message_text="/status",
        )
        context = create_mock_context()

        await bot.status_command(update, context)

        update.message.reply_text.assert_called_once()
        reply_text = update.message.reply_text.call_args[0][0]

        assert "All accounts are OK" in reply_text
        assert "✅" in reply_text


# ---------------------------------------------------------------------------
# Test: private_chat_allowed
# Scenario: Private chat with allowed_chat_id works (same as group chat with same ID)
# ---------------------------------------------------------------------------


class TestPrivateChatAllowed:
    async def test_private_chat_with_allowed_chat_id_succeeds(self) -> None:
        """Verify private chat with allowed_chat_id is allowed."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc-a", "threshold": 1000000},
            ],
        )

        balances = {"new-api:main:acc-a": 500000}
        monitor = create_mock_monitor(config, balances)

        bot = QuotaBot(config, monitor)

        # Use the same chat_id as allowed_chat_id (simulating private chat)
        update = create_mock_update(
            chat_id=config.telegram.allowed_chat_id,
            message_text="/balances",
        )
        context = create_mock_context()

        await bot.balances_command(update, context)

        # Should NOT return unauthorized
        update.message.reply_text.assert_called_once()
        reply_text = update.message.reply_text.call_args[0][0]
        assert "⛔ Unauthorized" not in reply_text

        # Should return balance info
        assert "new-api:main:acc-a" in reply_text


# ---------------------------------------------------------------------------
# Test: group_chat_denied_explicit
# Scenario: Group chat with different chat_id denied
# ---------------------------------------------------------------------------


class TestGroupChatDeniedExplicit:
    async def test_group_chat_with_different_chat_id_denied(self) -> None:
        """Verify group chat with different chat_id is denied."""
        config = create_test_config(
            new_api_accounts=[
                {"account_name": "acc-a", "threshold": 1000000},
            ],
        )

        balances = {"new-api:main:acc-a": 500000}
        monitor = create_mock_monitor(config, balances)

        bot = QuotaBot(config, monitor)

        # Group chat with DIFFERENT chat_id (not allowed_chat_id)
        update = create_mock_update(
            chat_id=-1009876543210,  # Different from allowed_chat_id - simulating group chat
            message_text="/balances",
        )
        context = create_mock_context()

        await bot.balances_command(update, context)

        update.message.reply_text.assert_called_once()
        reply_text = update.message.reply_text.call_args[0][0]
        assert "⛔ Unauthorized" in reply_text
