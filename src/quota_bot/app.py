"""Application lifecycle manager for quota-bot."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import sys
from datetime import time
from typing import TYPE_CHECKING

from quota_bot.config import AppConfig, load_config
from quota_bot.monitor import Monitor
from quota_bot.telegram_bot import QuotaBot

if TYPE_CHECKING:
    from telegram.ext import CallbackContext


logger = logging.getLogger(__name__)


def parse_args() -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(description="Quota Monitor Bot")
    parser.add_argument("--config", required=True, help="Path to config JSON file")
    parser.add_argument(
        "--dry-run-config",
        action="store_true",
        help="Validate config without starting the bot",
    )
    return parser.parse_args()


def setup_logging() -> None:
    """Configure logging for the application."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )


def dry_run_config(config: AppConfig, config_path: str) -> None:
    """Print config validation info and exit (no network calls)."""
    logger.info("Config validation successful. Dry-run mode: no network calls.")
    print(f"Config: {config_path}")
    print(f"Providers: {len(config.providers)}")
    print(f"Accounts: {sum(len(p.accounts) for p in config.providers)}")
    print(f"Timezone: {config.timezone}")
    print(f"Check interval: {config.schedule.check_interval_seconds}s")
    print(f"Daily reminder: {config.schedule.daily_reminder_time}")
    sys.exit(0)


class App:
    """Main application lifecycle manager."""

    def __init__(self, config: AppConfig):
        self.config = config
        self.monitor: Monitor | None = None
        self.bot: QuotaBot | None = None

    async def start(self) -> None:
        """Start the application:
        1. Create Monitor
        2. Create QuotaBot
        3. Register alert callback: monitor events -> bot.send_alert()
        4. Run startup_check()
        5. Schedule periodic checks via JobQueue
        6. Schedule daily reminders via JobQueue
        7. Start Telegram bot polling
        """
        # Create Monitor
        self.monitor = Monitor(self.config)

        # Create QuotaBot
        self.bot = QuotaBot(self.config, self.monitor)

        # Create and initialize Telegram application
        self.bot.create_application()
        await self.bot._app.initialize()
        await self.bot._app.start()

        # Run startup check and dispatch alerts
        events = await self.monitor.startup_check()
        await self._on_alert_events(events)

        # Schedule periodic checks via JobQueue
        self.bot._app.job_queue.run_repeating(
            callback=self._run_periodic_check,
            interval=self.config.schedule.check_interval_seconds,
        )

        # Schedule daily reminders via JobQueue
        reminder_time = self.config.schedule.daily_reminder_time
        hour, minute = map(int, reminder_time.split(":"))
        self.bot._app.job_queue.run_daily(
            callback=self._run_daily_reminder,
            time=time(hour=hour, minute=minute),
        )

        # Start Telegram polling
        await self.bot._app.updater.start_polling()

    async def _run_periodic_check(self, context: CallbackContext) -> None:
        """JobQueue callback for periodic balance checks."""
        if self.monitor is None:
            return
        events = await self.monitor.check_all()
        await self._on_alert_events(events)

    async def _run_daily_reminder(self, context: CallbackContext) -> None:
        """JobQueue callback for daily reminder checks."""
        if self.monitor is None:
            return
        events = await self.monitor.run_daily_reminder_check()
        await self._on_alert_events(events)

    async def _on_alert_events(self, events: list) -> None:
        """Callback for monitor to dispatch alert events to Telegram.

        Called after each startup_check(), run_daily_reminder_check().
        """
        if self.bot is None:
            return
        chat_id = self.config.telegram.allowed_chat_id
        for event in events:
            await self.bot.send_alert(chat_id=chat_id, event=event)

    async def shutdown(self) -> None:
        """Graceful shutdown:
        1. Stop Telegram bot
        2. Close monitor (closes all provider clients)
        3. Save final state
        """
        logger.info("Shutting down quota bot...")
        if self.bot is not None:
            await self.bot.stop()
        if self.monitor is not None:
            await self.monitor.close()
        logger.info("Quota bot shutdown complete.")


def main() -> None:
    """Main entry point."""
    args = parse_args()
    setup_logging()

    try:
        config = load_config(args.config)
    except Exception as e:
        logger.error("Failed to load config: %s", e)
        sys.exit(1)

    if args.dry_run_config:
        dry_run_config(config, args.config)

    async def run() -> None:
        app = App(config)
        try:
            await app.start()
            # Run forever until interrupted
            await asyncio.Event().wait()
        except (KeyboardInterrupt, SystemExit):
            await app.shutdown()

    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run())


if __name__ == "__main__":
    main()
