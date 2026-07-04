"""Telegram bot handlers for quota monitoring."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

from quota_bot.alerts import AlertEvent
from quota_bot.config import AppConfig
from quota_bot.monitor import Monitor

if TYPE_CHECKING:
    from telegram import Message

logger = logging.getLogger(__name__)


def _sanitize_for_display(message: str) -> str:
    """Remove potential secrets from messages before sending to Telegram.

    This is a second-pass sanitization for display purposes,
    in addition to the sanitization done in alerts.py.
    """
    import re

    # Redact long alphanumeric strings that look like tokens
    message = re.sub(r"[a-zA-Z0-9_.-]{20,}", "[REDACTED]", message)
    # Redact password= patterns
    message = re.sub(r"password[=:]\s*\S+", "password=[REDACTED]", message, flags=re.IGNORECASE)
    # Redact token= patterns
    message = re.sub(r"token[=:]\s*\S+", "token=[REDACTED]", message, flags=re.IGNORECASE)
    # Redact key= patterns
    message = re.sub(r"key[=:]\s*\S+", "key=[REDACTED]", message, flags=re.IGNORECASE)
    # Redact Bearer tokens
    message = re.sub(r"Bearer\s+[a-zA-Z0-9_.-]+", "Bearer [REDACTED]", message)
    # Redact Cookie patterns
    message = re.sub(r"Cookie[=:]\s*[^;\s]+", "Cookie=[REDACTED]", message, flags=re.IGNORECASE)
    return message


class QuotaBot:
    """Telegram bot for quota monitoring."""

    def __init__(self, config: AppConfig, monitor: Monitor):
        self.config = config
        self.monitor = monitor
        self._app: Application | None = None

    def _is_allowed(self, update: Update) -> bool:
        """Check if the update comes from the allowed chat."""
        if update.effective_chat is None:
            return False
        return update.effective_chat.id == self.config.telegram.allowed_chat_id

    def _get_provider_type(self, identity_key: str) -> str:
        """Get provider type from identity key."""
        if identity_key.startswith("new-api:"):
            return "new-api"
        elif identity_key.startswith("sub2api:"):
            return "sub2api"
        elif identity_key.startswith("xixi-api:"):
            return "xixi-api"
        raise ValueError(f"Unknown identity key format: {identity_key}")

    async def _reply(self, update: Update, text: str) -> Message:
        """Send a reply message."""
        return await update.message.reply_text(text, disable_notification=True)

    async def help_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /help command."""
        if not self._is_allowed(update):
            await self._reply(update, "⛔ Unauthorized")
            return

        help_text = """Quota Monitor Bot

/balance <instance> <account> — Check specific account balance
/balances — Check all account balances
/status — Show monitoring status
/help — Show this help message"""
        await self._reply(update, help_text)

    async def balance_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /balance <instance_name> <account_name> command.

        Shows balance for a specific account.
        """
        if not self._is_allowed(update):
            await self._reply(update, "⛔ Unauthorized")
            return

        # Parse arguments
        if not context.args or len(context.args) < 2:
            await self._reply(
                update,
                "Usage: /balance <instance_name> <account_name>\nExample: /balance newapi-main account-a",
            )
            return

        instance_name = context.args[0]
        account_name = context.args[1]

        # Find the identity key
        identity_key = None
        for provider in self.config.providers:
            if provider.instance_name == instance_name:
                identity_key = provider.identity_key(account_name)
                break

        if identity_key is None:
            await self._reply(
                update,
                f"Unknown instance '{instance_name}'. Use /balances to see all accounts.",
            )
            return

        # Get client and check balance
        client = self.monitor._clients.get(identity_key)
        if client is None:
            await self._reply(update, f"Account not found: {identity_key}")
            return

        try:
            await client.login()
            balance = await client.get_balance()
            threshold = self.monitor._get_threshold_for_identity(identity_key)
            provider_type = self._get_provider_type(identity_key)

            message = await self._format_balance_message(identity_key, balance, threshold, provider_type, client)
            await self._reply(update, message)

        except Exception as e:
            logger.warning("%s: Failed to get balance: %s", identity_key, e)
            await self._reply(update, f"Error checking balance: {_sanitize_for_display(str(e))}")

    async def balances_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /balances command.

        Shows balance for ALL accounts in a single message.
        """
        if not self._is_allowed(update):
            await self._reply(update, "⛔ Unauthorized")
            return

        lines: list[str] = []
        has_errors = False

        for identity_key, client in self.monitor._clients.items():
            try:
                await client.login()
                balance = await client.get_balance()
                threshold = self.monitor._get_threshold_for_identity(identity_key)
                provider_type = self._get_provider_type(identity_key)

                account_line = await self._format_balance_line(identity_key, balance, threshold, provider_type, client)
                lines.append(account_line)

            except Exception as e:
                logger.warning("%s: Failed to get balance: %s", identity_key, e)
                has_errors = True
                lines.append(f"❌ {identity_key}\nError: {_sanitize_for_display(str(e))}")

        if not lines:
            await self._reply(update, "No accounts configured.")
            return

        message = "\n\n".join(lines)
        if has_errors:
            message += "\n\n⚠️ Some accounts had errors."
        await self._reply(update, message)

    async def status_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Handle /status command.

        Shows overall monitoring status:
        - Last check time
        - Number of accounts LOW / OK / ERROR
        - List of LOW accounts
        - List of ERROR accounts
        """
        if not self._is_allowed(update):
            await self._reply(update, "⛔ Unauthorized")
            return

        state = self.monitor.state
        last_check = state.last_check_at or "Never"

        low_accounts: list[str] = []
        ok_accounts: list[str] = []
        error_accounts: list[str] = []

        for identity_key, account_state in state.accounts.items():
            if account_state.consecutive_failures >= 3:
                error_accounts.append(f"{identity_key} ({account_state.consecutive_failures} failures)")
            elif account_state.is_low:
                low_accounts.append(identity_key)
            else:
                ok_accounts.append(identity_key)

        # Check current status by getting fresh balances for all accounts
        current_low: list[str] = []
        current_ok: list[str] = []
        current_error: list[str] = []

        for identity_key, client in self.monitor._clients.items():
            try:
                threshold = self.monitor._get_threshold_for_identity(identity_key)
                balance = await client.get_balance()
                if balance <= threshold:
                    current_low.append(identity_key)
                else:
                    current_ok.append(identity_key)
            except Exception:
                current_error.append(identity_key)

        lines: list[str] = []
        lines.append(f"Last check: {last_check}")
        lines.append(f"Status: {len(current_low)} LOW, {len(current_ok)} OK, {len(current_error)} ERROR")

        if current_low:
            lines.append("\n🔴 LOW Accounts:")
            for key in current_low:
                lines.append(f"  • {key}")

        if current_error:
            lines.append("\n❌ ERROR Accounts:")
            for key in current_error:
                # Get consecutive failures count
                failures = state.accounts.get(key, None)
                fail_count = failures.consecutive_failures if failures else 0
                lines.append(f"  • {key} ({fail_count} failures)")

        if not current_low and not current_error:
            lines.append("\n✅ All accounts are OK")

        await self._reply(update, "\n".join(lines))

    async def send_message(self, chat_id: int, text: str) -> None:
        """Send a plain text message to a chat."""
        if self._app is None:
            return
        try:
            await self._app.bot.send_message(chat_id=chat_id, text=text, disable_notification=True)
        except Exception as e:
            logger.error("Failed to send message to %d: %s", chat_id, e)

    async def send_alert(self, chat_id: int, event: AlertEvent) -> None:
        """Send an alert message to the configured chat.

        Called by the monitor when alert events are emitted.
        Formats the event into a human-readable Telegram message.
        """
        if self._app is None:
            logger.error("Cannot send alert: application not initialized")
            return

        message = await self._format_alert_message(event)
        try:
            await self._app.bot.send_message(
                chat_id=chat_id,
                text=message,
                disable_notification=True,
            )
        except Exception as e:
            logger.error("Failed to send alert to %d: %s", chat_id, e)

    async def _format_balance_message(
        self,
        identity_key: str,
        balance: float | int,
        threshold: float | int,
        provider_type: str,
        client,
    ) -> str:
        """Format a full balance message for a single account."""
        is_low = balance <= threshold
        status_emoji = "🔴" if is_low else "🟢"
        status_text = "LOW ⚠️" if is_low else "OK"

        if provider_type == "new-api":
            # Convert raw quota to USD for unified display
            try:
                usd_balance = await client.get_display_balance(int(balance))
                balance_str = f"${usd_balance:.2f} USD"
                usd_threshold = await client.get_display_balance(int(threshold))
                threshold_str = f"${usd_threshold:.2f} USD"
            except Exception:
                balance_str = f"{balance:,} quota"
                threshold_str = f"{threshold:,} quota"
        elif provider_type == "xixi-api":
            unit = client.get_last_unit() if client is not None and hasattr(client, "get_last_unit") else "USD"
            balance_str = f"{balance:.2f} {unit}"
            threshold_str = f"{threshold:.2f} {unit}"
        else:
            balance_str = f"${balance:.2f} USD"
            threshold_str = f"${threshold:.2f} USD"

        return (
            f"{status_emoji} {identity_key}\nBalance: {balance_str}\nThreshold: {threshold_str}\nStatus: {status_text}"
        )

    async def _format_balance_line(
        self,
        identity_key: str,
        balance: float | int,
        threshold: float | int,
        provider_type: str,
        client,
    ) -> str:
        """Format a balance line for the /balances output."""
        is_low = balance <= threshold
        status_emoji = "🔴" if is_low else "🟢"

        if provider_type == "new-api":
            try:
                usd = await client.get_display_balance(int(balance))
                balance_str = f"${usd:.2f} USD"
            except Exception:
                balance_str = f"{balance:,} quota"
        elif provider_type == "xixi-api":
            unit = client.get_last_unit() if client is not None and hasattr(client, "get_last_unit") else "USD"
            balance_str = f"{balance:.2f} {unit}"
        else:
            balance_str = f"${balance:.2f} USD"
        return f"{status_emoji} {identity_key}\n{balance_str}"

    async def _format_alert_message(self, event: AlertEvent) -> str:
        """Format an alert event into a Telegram message.

        Converts new-api raw quota to USD for display when possible.
        """
        identity_key = event.identity_key

        # Balance event types get USD conversion for new-api
        if event.event_type in ("low_crossing", "daily_low_reminder", "recovered"):
            provider_type = self._get_provider_type(identity_key) if ":" in identity_key else None
            balance_str = await self._format_balance_value(event.balance, provider_type, identity_key)
            threshold_str = await self._format_balance_value(event.threshold, provider_type, identity_key)

            if event.event_type == "low_crossing":
                return (
                    f"⚠️ Low Balance Alert\n"
                    f"{identity_key}\n"
                    f"Balance: {balance_str} dropped below threshold {threshold_str}"
                )
            elif event.event_type == "daily_low_reminder":
                return (
                    f"⏰ Daily Reminder\n{identity_key}\nBalance: {balance_str} still below threshold {threshold_str}"
                )
            elif event.event_type == "recovered":
                return (
                    f"✅ Balance Recovered\n"
                    f"{identity_key}\n"
                    f"Balance: {balance_str} recovered above threshold {threshold_str}"
                )

        elif event.event_type == "provider_error_warning":
            sanitized = _sanitize_for_display(event.message)
            return f"❌ Provider Error\n{identity_key}\n{sanitized}"

        else:
            return f"ℹ️ Alert\n{identity_key}\n{_sanitize_for_display(event.message)}"

        return f"ℹ️ Alert\n{identity_key}\n{_sanitize_for_display(event.message)}"

    async def _format_balance_value(
        self, value: float | int | None, provider_type: str | None, identity_key: str
    ) -> str:
        """Format a balance or threshold value with USD conversion for new-api."""
        if value is None:
            return str(value)
        if provider_type == "new-api":
            try:
                client = self.monitor._clients.get(identity_key)
                if client is not None:
                    usd = await client.get_display_balance(int(value))
                    return f"${usd:.2f} USD"
            except Exception:
                pass
            return f"${value:,} quota (raw)"
        elif provider_type == "sub2api":
            return f"${value:.2f} USD"
        elif provider_type == "xixi-api":
            unit = "USD"
            try:
                client = self.monitor._clients.get(identity_key)
                if client is not None and hasattr(client, "get_last_unit"):
                    unit = client.get_last_unit()
            except Exception:
                pass
            return f"{value:.2f} {unit}"
        return str(value)

    def create_application(self) -> Application:
        """Create the telegram-bot Application with handlers."""
        import os

        bot_token = os.environ[self.config.telegram.bot_token_env]

        self._app = Application.builder().token(bot_token).build()

        # Register command handlers
        self._app.add_handler(CommandHandler("help", self.help_command))
        self._app.add_handler(CommandHandler("balance", self.balance_command))
        self._app.add_handler(CommandHandler("balances", self.balances_command))
        self._app.add_handler(CommandHandler("status", self.status_command))
        self._app.add_handler(CommandHandler("status", self.status_command))
        return self._app

    async def start(self) -> None:
        """Start the Telegram bot."""
        if self._app is None:
            self.create_application()

        await self._app.initialize()
        await self._app.start()
        await self._app.updater.start_polling()

    async def stop(self) -> None:
        """Stop the Telegram bot."""
        if self._app is not None:
            await self._app.stop()
            await self._app.shutdown()
