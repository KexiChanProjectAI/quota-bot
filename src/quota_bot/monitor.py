"""Scheduler and monitoring orchestration for quota-bot."""

from __future__ import annotations

import logging

from quota_bot.alerts import AlertEngine, AlertEvent
from quota_bot.config import (
    AppConfig,
    NewApiAccountConfig,
    NewApiProviderConfig,
    Sub2ApiAccountConfig,
    Sub2ApiProviderConfig,
    XixiApiAccountConfig,
    XixiApiProviderConfig,
)
from quota_bot.providers.errors import ProviderError, Unsupported2FAError
from quota_bot.providers.new_api import NewApiClient
from quota_bot.providers.sub2api import Sub2ApiClient
from quota_bot.providers.xixi_api import XixiApiClient
from quota_bot.state import load_state, save_state

logger = logging.getLogger(__name__)


class BalanceResult:
    """Result of a balance check for one account."""

    identity_key: str
    balance: float | int
    threshold: float | int
    provider_type: str  # "new-api", "sub2api", or "xixi-api"
    instance_name: str
    account_name: str


class Monitor:
    """Orchestrates periodic balance checks across all configured providers."""

    def __init__(self, config: AppConfig):
        self.config = config
        self.state = load_state(config.state.path)
        self.alert_engine = AlertEngine(self.state, config.timezone)
        self._clients: dict[str, NewApiClient | Sub2ApiClient | XixiApiClient] = {}
        self._setup_clients()

    def _setup_clients(self) -> None:
        """Create provider clients from config."""
        for provider in self.config.providers:
            if isinstance(provider, NewApiProviderConfig):
                for account in provider.accounts:
                    identity_key = provider.identity_key(account.account_name)
                    client = NewApiClient(
                        base_url=account.base_url,
                        username=account.username,
                        password=account.password,
                        access_token=account.access_token,
                    )
                    self._clients[identity_key] = client
            elif isinstance(provider, Sub2ApiProviderConfig):
                for account in provider.accounts:
                    identity_key = provider.identity_key(account.account_name)
                    client = Sub2ApiClient(
                        base_url=account.base_url,
                        email=account.email,
                        password=account.password,
                        instance_name=provider.instance_name,
                    )
                    self._clients[identity_key] = client
            elif isinstance(provider, XixiApiProviderConfig):
                for account in provider.accounts:
                    identity_key = provider.identity_key(account.account_name)
                    client = XixiApiClient(
                        base_url=account.base_url,
                        api_key=account.api_key,
                        instance_name=provider.instance_name,
                    )
                    self._clients[identity_key] = client

    async def check_all(self) -> list[AlertEvent]:
        """Run balance check for ALL accounts. Returns all emitted events.

        - Each provider check runs independently
        - Partial failures do NOT block healthy providers
        - Errors are tracked via alert_engine.process_error()
        - State is saved after each full check cycle
        - All error messages are sanitized (no secrets)
        """
        all_events: list[AlertEvent] = []

        # Check all accounts concurrently
        import asyncio

        tasks = [self.check_account(identity_key) for identity_key in self._clients]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        for result in results:
            if isinstance(result, Exception):
                # Unexpected error - log but don't crash
                logger.error("Unexpected error in check_all: %s", result)
                continue
            all_events.extend(result)

        # Save state after full check cycle
        save_state(self.state, self.config.state.path)

        return all_events

    async def check_account(self, identity_key: str) -> list[AlertEvent]:
        """Check a single account balance and process alerts.

        Steps:
        1. Login if needed (first time or after token expiry)
        2. Fetch balance
        3. Compare with threshold via alert_engine.process_balance()
        4. Return emitted events

        On error:
        - Log sanitized error (no secrets)
        - Call alert_engine.process_error() with sanitized message
        - Return error events
        """
        client = self._clients.get(identity_key)
        if client is None:
            logger.warning("No client found for identity_key: %s", identity_key)
            return []

        # Get threshold from config
        threshold = self._get_threshold_for_identity(identity_key)
        try:
            # Login if needed
            await client.login()
            # Fetch balance
            balance = await client.get_balance()

            # Process balance through alert engine
            events = self.alert_engine.process_balance(
                identity_key=identity_key,
                balance=balance,
                threshold=threshold,
            )
            logger.debug(
                "%s: checked balance=%s, threshold=%s, events=%d",
                identity_key,
                balance,
                threshold,
                len(events),
            )
            return events

        except Unsupported2FAError as e:
            # 2FA is permanent failure - log warning and skip
            logger.warning("%s: %s", identity_key, e)
            # Treat as error with sanitized message
            return self.alert_engine.process_error(
                identity_key=identity_key,
                error_message=str(e),
            )

        except ProviderError as e:
            # Log sanitized error
            logger.warning("%s: %s", identity_key, e)
            return self.alert_engine.process_error(
                identity_key=identity_key,
                error_message=str(e),
            )

    def _get_threshold_for_identity(self, identity_key: str) -> float | int:
        """Get threshold for an identity key from config."""
        for provider in self.config.providers:
            for account in provider.accounts:
                if provider.identity_key(account.account_name) == identity_key:
                    if isinstance(account, NewApiAccountConfig):
                        return account.threshold  # raw quota integer
                    elif isinstance(account, Sub2ApiAccountConfig):
                        return account.threshold  # USD float
                    elif isinstance(account, XixiApiAccountConfig):
                        return account.threshold  # native-unit float
        raise ValueError(f"Unknown identity key: {identity_key}")

    def _get_provider_type_for_identity(self, identity_key: str) -> str:
        """Get provider type for an identity key."""
        if identity_key.startswith("new-api:"):
            return "new-api"
        elif identity_key.startswith("sub2api:"):
            return "sub2api"
        elif identity_key.startswith("xixi-api:"):
            return "xixi-api"
        raise ValueError(f"Unknown identity key format: {identity_key}")

    async def startup_check(self) -> list[AlertEvent]:
        """Run an immediate balance check at bot startup.

        Same as check_all() but called once at startup.
        """
        return await self.check_all()

    async def run_periodic_checks(self) -> None:
        """Run periodic balance checks at configured interval.

        This is called by the scheduler (python-telegram-bot JobQueue).
        """
        await self.check_all()

    async def run_daily_reminder_check(self) -> list[AlertEvent]:
        """Check if it's daily reminder time and process reminders.

        Called by the scheduler at 09:00 in configured timezone.
        For each account that is LOW, emit daily_low_reminder if due.

        Returns:
            List of AlertEvent instances emitted during the reminder check.
        """
        # Check if it's daily reminder time
        if not self.alert_engine.is_daily_reminder_time():
            return []

        # Check all accounts that are currently LOW
        all_events: list[AlertEvent] = []

        for identity_key, client in self._clients.items():
            account_state = self.state.accounts.get(identity_key)
            if account_state is None or not account_state.is_low:
                continue

            threshold = self._get_threshold_for_identity(identity_key)

            try:
                # Login if needed
                await client.login()
                # Fetch current balance
                balance = await client.get_balance()

                # Process balance - this will emit daily_low_reminder if due
                events = self.alert_engine.process_balance(
                    identity_key=identity_key,
                    balance=balance,
                    threshold=threshold,
                )
                all_events.extend(events)

            except Unsupported2FAError as e:
                logger.warning("%s: %s", identity_key, e)
                all_events.extend(
                    self.alert_engine.process_error(
                        identity_key=identity_key,
                        error_message=str(e),
                    )
                )
            except ProviderError as e:
                logger.warning("%s: %s", identity_key, e)
                all_events.extend(
                    self.alert_engine.process_error(
                        identity_key=identity_key,
                        error_message=str(e),
                    )
                )

        # Save state after reminder check
        save_state(self.state, self.config.state.path)

        # Log reminder events
        if all_events:
            logger.info("Daily reminder check emitted %d events", len(all_events))

        return all_events

    async def close(self) -> None:
        """Close all provider clients."""
        for client in self._clients.values():
            await client.close()
        self._clients.clear()
