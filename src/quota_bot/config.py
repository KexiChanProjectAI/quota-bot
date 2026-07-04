"""Configuration models and loader for quota-bot."""

from __future__ import annotations

import json
import os
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class TelegramConfig(BaseModel):
    """Telegram bot configuration."""

    bot_token_env: str  # env var name holding the bot token (NOT the token itself)
    allowed_chat_id: int  # negative int for groups


class ScheduleConfig(BaseModel):
    """Schedule configuration for periodic checks."""

    check_interval_seconds: int = 600
    daily_reminder_time: str = "09:00"  # HH:MM format


class NewApiAccountConfig(BaseModel):
    """Account configuration for new-api provider."""

    account_name: str
    base_url: str  # e.g. "http://localhost:3001"
    username: str
    password: str  # plaintext password (config.json is gitignored)
    threshold: int  # raw quota integer; compared with <=
    access_token: str | None = None  # optional plaintext access token

    @field_validator("threshold")
    @classmethod
    def threshold_must_be_non_negative(cls, v: int) -> int:
        if v < 0:
            raise ValueError("threshold must be >= 0 for new-api accounts (raw quota)")
        return v


class Sub2ApiAccountConfig(BaseModel):
    """Account configuration for sub2api provider."""

    account_name: str
    base_url: str  # e.g. "https://crs.example.com"
    email: str
    password: str  # plaintext password (config.json is gitignored)
    threshold: float  # USD balance; compared with <=

    @field_validator("threshold")
    @classmethod
    def threshold_must_be_non_negative(cls, v: float) -> float:
        if v < 0.0:
            raise ValueError("threshold must be >= 0.0 for sub2api accounts (USD balance)")
        return v


class XixiApiAccountConfig(BaseModel):
    """Account configuration for xixi-api provider (bare API key)."""

    account_name: str
    base_url: str = "https://xixiapi.cc"
    api_key: str  # plaintext API key (config.json is gitignored)
    threshold: float  # native balance value in whatever unit the API reports; compared with <=

    @field_validator("threshold")
    @classmethod
    def threshold_must_be_non_negative(cls, v: float) -> float:
        if v < 0.0:
            raise ValueError("threshold must be >= 0.0 for xixi-api accounts (native unit balance)")
        return v


class NewApiProviderConfig(BaseModel):
    """Provider configuration for new-api instance."""

    provider_type: Literal["new-api"] = "new-api"
    instance_name: str
    accounts: list[NewApiAccountConfig]

    def identity_key(self, account_name: str) -> str:
        return f"new-api:{self.instance_name}:{account_name}"


class Sub2ApiProviderConfig(BaseModel):
    """Provider configuration for sub2api instance."""

    provider_type: Literal["sub2api"] = "sub2api"
    instance_name: str
    accounts: list[Sub2ApiAccountConfig]

    def identity_key(self, account_name: str) -> str:
        return f"sub2api:{self.instance_name}:{account_name}"


class XixiApiProviderConfig(BaseModel):
    """Provider configuration for xixi-api instance."""

    provider_type: Literal["xixi-api"] = "xixi-api"
    instance_name: str
    accounts: list[XixiApiAccountConfig]

    def identity_key(self, account_name: str) -> str:
        return f"xixi-api:{self.instance_name}:{account_name}"


class StateConfig(BaseModel):
    """State persistence configuration."""

    path: str = "state.json"


class AppConfig(BaseModel):
    """Root application configuration."""

    telegram: TelegramConfig
    schedule: ScheduleConfig = ScheduleConfig()
    timezone: str | None = None  # IANA timezone; None = system local
    state: StateConfig = StateConfig()
    providers: list[
        Annotated[
            NewApiProviderConfig | Sub2ApiProviderConfig | XixiApiProviderConfig, Field(discriminator="provider_type")
        ]
    ]

    @model_validator(mode="after")
    def validate_no_duplicate_identity_keys(self) -> AppConfig:
        """Ensure no duplicate provider identity keys across all providers."""
        identity_keys: set[str] = set()
        duplicates: list[str] = []

        for provider in self.providers:
            for account in provider.accounts:
                key = provider.identity_key(account.account_name)
                if key in identity_keys:
                    duplicates.append(key)
                identity_keys.add(key)

        if duplicates:
            raise ValueError(f"Duplicate provider identity keys found: {duplicates}")

        return self

    @model_validator(mode="after")
    def validate_no_empty_account_lists(self) -> AppConfig:
        """Ensure no provider has an empty account list."""
        for provider in self.providers:
            if len(provider.accounts) == 0:
                raise ValueError(f"Provider '{provider.instance_name}' has an empty account list")
        return self

    @model_validator(mode="after")
    def validate_telegram_bot_token(self) -> AppConfig:
        """Validate that the Telegram bot token env var exists."""
        token_env = self.telegram.bot_token_env
        if token_env not in os.environ:
            raise ValueError(f"Telegram bot token env var '{token_env}' is not set")
        return self

    def provider_identities(self) -> list[str]:
        """Return all provider identity keys."""
        identities: list[str] = []
        for provider in self.providers:
            for account in provider.accounts:
                identities.append(provider.identity_key(account.account_name))
        return identities


def load_config(path: str) -> AppConfig:
    """
    Load and validate configuration from a JSON file.

    Resolves env var references at load time.
    Raises clear errors for missing env vars or validation failures.
    """
    try:
        with open(path) as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        raise ValueError(f"Invalid JSON in config file: {e}") from e
    except OSError as e:
        raise ValueError(f"Failed to read config file '{path}': {e}") from e

    try:
        config = AppConfig.model_validate(data)
    except Exception as e:
        raise ValueError(f"Config validation failed: {e}") from e

    return config
