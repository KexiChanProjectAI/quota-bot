"""Comprehensive tests for config validation."""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

# Ensure src is on path for imports
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from quota_bot.config import (
    AppConfig,
    ScheduleConfig,
    TelegramConfig,
    load_config,
)


def write_config_file(data: dict[str, Any]) -> tuple[str, Path]:
    """Write config data to a temp file and return (path, Path)."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        json.dump(data, f)
        return f.name, Path(f.name)


def clean_config_file(path: str) -> None:
    """Remove temp config file."""
    with contextlib.suppress(OSError):
        os.unlink(path)


class TestScheduleDefaults:
    """Test 9: Schedule defaults — 600s interval, "09:00" reminder."""

    def test_schedule_defaults(self) -> None:
        """Verify schedule defaults are correctly applied."""
        config = ScheduleConfig()
        assert config.check_interval_seconds == 600
        assert config.daily_reminder_time == "09:00"


class TestTimezoneField:
    """Test 10: Timezone field — None defaults to system local."""

    def test_timezone_none_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify timezone field defaults to None."""
        monkeypatch.setenv("TEST_TOKEN", "test_token")
        telegram = TelegramConfig(bot_token_env="TEST_TOKEN", allowed_chat_id=-1001)
        config = AppConfig(telegram=telegram, providers=[])
        assert config.timezone is None

    def test_timezone_set(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify timezone can be set."""
        monkeypatch.setenv("TEST_TOKEN", "test_token")
        telegram = TelegramConfig(bot_token_env="TEST_TOKEN", allowed_chat_id=-1001)
        config = AppConfig(telegram=telegram, timezone="America/New_York", providers=[])
        assert config.timezone == "America/New_York"


class TestValidMultiProviderConfig:
    """Test 1: Valid multi-provider config loads — verify identity keys."""

    def test_valid_multi_provider_config(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test loading a valid multi-provider config with identity keys."""
        monkeypatch.setenv("TEST_TOKEN", "test_token_value")

        data = {
            "telegram": {"bot_token_env": "TEST_TOKEN", "allowed_chat_id": -1001234567890},
            "schedule": {"check_interval_seconds": 300, "daily_reminder_time": "10:00"},
            "providers": [
                {
                    "provider_type": "new-api",
                    "instance_name": "main",
                    "accounts": [
                        {
                            "account_name": "acc_a",
                            "base_url": "http://localhost:3001",
                            "username": "user_a",
                            "password": "pass_a",
                            "threshold": 500000,
                        },
                        {
                            "account_name": "acc_b",
                            "base_url": "http://localhost:3001",
                            "username": "user_b",
                            "password": "pass_b",
                            "threshold": 1000000,
                        },
                    ],
                },
                {
                    "provider_type": "sub2api",
                    "instance_name": "secondary",
                    "accounts": [
                        {
                            "account_name": "acc_c",
                            "base_url": "https://api.example.com",
                            "email": "email_c@example.com",
                            "password": "pass_c",
                            "threshold": 10.0,
                        },
                    ],
                },
            ],
        }

        path, path_obj = write_config_file(data)
        try:
            config = load_config(path)
            identities = config.provider_identities()

            assert "new-api:main:acc_a" in identities
            assert "new-api:main:acc_b" in identities
            assert "sub2api:secondary:acc_c" in identities
            assert len(identities) == 3
        finally:
            clean_config_file(path)


class TestMissingTelegramTokenEnvVar:
    """Test 2: Missing Telegram token env var — clear error."""

    def test_missing_telegram_token_env_var(self) -> None:
        """Test that missing Telegram token env var raises clear error."""
        # Ensure the env var is not set
        os.environ.pop("NONEXISTENT_TOKEN", None)

        data = {
            "telegram": {"bot_token_env": "NONEXISTENT_TOKEN", "allowed_chat_id": -1001},
            "providers": [],
        }

        path, path_obj = write_config_file(data)
        try:
            with pytest.raises(ValueError, match="NONEXISTENT_TOKEN"):
                load_config(path)
        finally:
            clean_config_file(path)


class TestInvalidProviderType:
    """Test 3: Invalid provider type — validation error."""

    def test_invalid_provider_type(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that invalid provider type raises validation error."""
        monkeypatch.setenv("TEST_TOKEN", "test_token")

        data = {
            "telegram": {"bot_token_env": "TEST_TOKEN", "allowed_chat_id": -1001},
            "providers": [
                {
                    "provider_type": "invalid-type",
                    "instance_name": "test",
                    "accounts": [],
                },
            ],
        }

        path, path_obj = write_config_file(data)
        try:
            with pytest.raises(ValueError, match="provider_type"):
                load_config(path)
        finally:
            clean_config_file(path)


class TestDuplicateProviderIdentityKey:
    """Test 4: Duplicate provider identity key — validation error."""

    def test_duplicate_identity_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that duplicate identity keys are detected."""
        monkeypatch.setenv("TEST_TOKEN", "test_token")

        data = {
            "telegram": {"bot_token_env": "TEST_TOKEN", "allowed_chat_id": -1001},
            "providers": [
                {
                    "provider_type": "new-api",
                    "instance_name": "main",
                    "accounts": [
                        {
                            "account_name": "acc_a",
                            "base_url": "http://localhost:3001",
                            "username": "user_a",
                            "password": "pass_a",
                            "threshold": 500000,
                        },
                    ],
                },
                {
                    "provider_type": "new-api",
                    "instance_name": "main",
                    "accounts": [
                        {
                            "account_name": "acc_a",
                            "base_url": "http://localhost:3001",
                            "username": "user_a2",
                            "password": "pass_b",
                            "threshold": 600000,
                        },
                    ],
                },
            ],
        }

        path, path_obj = write_config_file(data)
        try:
            with pytest.raises(ValueError, match="Duplicate provider identity keys"):
                load_config(path)
        finally:
            clean_config_file(path)


class TestEmptyAccountList:
    """Test 5: Empty account list — validation error."""

    def test_empty_account_list(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that empty account lists are rejected."""
        monkeypatch.setenv("TEST_TOKEN", "test_token")

        data = {
            "telegram": {"bot_token_env": "TEST_TOKEN", "allowed_chat_id": -1001},
            "providers": [
                {
                    "provider_type": "new-api",
                    "instance_name": "empty-provider",
                    "accounts": [],
                },
            ],
        }

        path, path_obj = write_config_file(data)
        try:
            with pytest.raises(ValueError, match="empty account list"):
                load_config(path)
        finally:
            clean_config_file(path)


class TestNegativeThresholds:
    """Test 6: Negative thresholds — validation error naming provider/account."""

    def test_negative_newapi_threshold(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that negative new-api thresholds are rejected."""
        monkeypatch.setenv("TEST_TOKEN", "test_token")

        data = {
            "telegram": {"bot_token_env": "TEST_TOKEN", "allowed_chat_id": -1001},
            "providers": [
                {
                    "provider_type": "new-api",
                    "instance_name": "test-provider",
                    "accounts": [
                        {
                            "account_name": "bad-account",
                            "base_url": "http://localhost:3001",
                            "username": "user",
                            "password": "pass",
                            "threshold": -100,
                        },
                    ],
                },
            ],
        }

        path, path_obj = write_config_file(data)
        try:
            with pytest.raises(ValueError) as exc_info:
                load_config(path)
            error_msg = str(exc_info.value)
            assert "threshold must be >= 0" in error_msg
            assert "new-api" in error_msg
        finally:
            clean_config_file(path)

    def test_negative_sub2api_threshold(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that negative sub2api thresholds are rejected."""
        monkeypatch.setenv("TEST_TOKEN", "test_token")

        data = {
            "telegram": {"bot_token_env": "TEST_TOKEN", "allowed_chat_id": -1001},
            "providers": [
                {
                    "provider_type": "sub2api",
                    "instance_name": "sub2-provider",
                    "accounts": [
                        {
                            "account_name": "bad-account",
                            "base_url": "https://api.example.com",
                            "email": "user@example.com",
                            "password": "pass",
                            "threshold": -5.50,
                        },
                    ],
                },
            ],
        }

        path, path_obj = write_config_file(data)
        try:
            with pytest.raises(ValueError) as exc_info:
                load_config(path)
            error_msg = str(exc_info.value)
            assert "threshold must be >= 0" in error_msg
            assert "sub2api" in error_msg
        finally:
            clean_config_file(path)


class TestInvalidJSON:
    """Test 7: Invalid JSON — clear error."""

    def test_invalid_json(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that invalid JSON raises a clear error."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            f.write("{ invalid json }")
            f.flush()
            with pytest.raises(ValueError, match="Invalid JSON"):
                load_config(f.name)
        clean_config_file(f.name)


class TestThresholdValidation:
    """Additional tests for threshold validation edge cases."""

    def test_zero_threshold_is_valid(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that zero thresholds are valid (edge case)."""
        monkeypatch.setenv("TEST_TOKEN", "test_token")

        data = {
            "telegram": {"bot_token_env": "TEST_TOKEN", "allowed_chat_id": -1001},
            "providers": [
                {
                    "provider_type": "new-api",
                    "instance_name": "test",
                    "accounts": [
                        {
                            "account_name": "acc",
                            "base_url": "http://localhost:3001",
                            "username": "user",
                            "password": "pass",
                            "threshold": 0,
                        },
                    ],
                },
            ],
        }

        path, path_obj = write_config_file(data)
        try:
            config = load_config(path)
            assert config.providers[0].accounts[0].threshold == 0
        finally:
            clean_config_file(path)

    def test_sub2api_zero_threshold_valid(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that zero USD thresholds are valid for sub2api."""
        monkeypatch.setenv("TEST_TOKEN", "test_token")

        data = {
            "telegram": {"bot_token_env": "TEST_TOKEN", "allowed_chat_id": -1001},
            "providers": [
                {
                    "provider_type": "sub2api",
                    "instance_name": "test",
                    "accounts": [
                        {
                            "account_name": "acc",
                            "base_url": "https://api.example.com",
                            "email": "user@example.com",
                            "password": "pass",
                            "threshold": 0.0,
                        },
                    ],
                },
            ],
        }

        path, path_obj = write_config_file(data)
        try:
            config = load_config(path)
            assert config.providers[0].accounts[0].threshold == 0.0
        finally:
            clean_config_file(path)


# ---------------------------------------------------------------------------
# xixi-api config validation tests
# ---------------------------------------------------------------------------


class TestXixiApiProviderConfig:
    """xixi-api provider config validation."""

    def test_valid_xixi_api_config_loads(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A valid xixi-api provider block loads with the expected identity_key."""
        monkeypatch.setenv("TEST_TOKEN", "test_token")

        data = {
            "telegram": {"bot_token_env": "TEST_TOKEN", "allowed_chat_id": -1001},
            "providers": [
                {
                    "provider_type": "xixi-api",
                    "instance_name": "xixi-main",
                    "accounts": [
                        {
                            "account_name": "acc_x",
                            "api_key": "sk-fake-key",
                            "threshold": 5.0,
                        },
                    ],
                },
            ],
        }

        path, path_obj = write_config_file(data)
        try:
            config = load_config(path)
            identities = config.provider_identities()
            assert "xixi-api:xixi-main:acc_x" in identities
            # default base_url is xixiapi.cc
            assert config.providers[0].accounts[0].base_url == "https://xixiapi.cc"
        finally:
            clean_config_file(path)

    def test_xixi_api_negative_threshold_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Negative xixi-api thresholds are rejected."""
        monkeypatch.setenv("TEST_TOKEN", "test_token")

        data = {
            "telegram": {"bot_token_env": "TEST_TOKEN", "allowed_chat_id": -1001},
            "providers": [
                {
                    "provider_type": "xixi-api",
                    "instance_name": "xixi-main",
                    "accounts": [
                        {
                            "account_name": "acc_x",
                            "api_key": "sk-fake-key",
                            "threshold": -1.0,
                        },
                    ],
                },
            ],
        }

        path, path_obj = write_config_file(data)
        try:
            with pytest.raises(ValueError) as exc_info:
                load_config(path)
            error_msg = str(exc_info.value)
            assert "threshold must be >= 0" in error_msg
            assert "xixi-api" in error_msg
        finally:
            clean_config_file(path)

    def test_xixi_api_duplicate_identity_key_across_providers_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Duplicate identity key is rejected by validate_no_duplicate_identity_keys.

        We use two xixi-api providers sharing the same (instance_name, account_name),
        which produces two identical "xixi-api:shared:acc" identity keys. (Identity
        keys are already distinguished across provider types by their prefix, so
        only same-prefix duplicates trigger the validator — but the test pattern
        from the existing duplicate-key test applies equally here.)
        """
        monkeypatch.setenv("TEST_TOKEN", "test_token")

        data = {
            "telegram": {"bot_token_env": "TEST_TOKEN", "allowed_chat_id": -1001},
            "providers": [
                {
                    "provider_type": "xixi-api",
                    "instance_name": "shared",
                    "accounts": [
                        {
                            "account_name": "acc",
                            "api_key": "sk-fake-key-1",
                            "threshold": 5.0,
                        },
                    ],
                },
                {
                    "provider_type": "xixi-api",
                    "instance_name": "shared",
                    "accounts": [
                        {
                            "account_name": "acc",
                            "api_key": "sk-fake-key-2",
                            "threshold": 5.0,
                        },
                    ],
                },
            ],
        }

        path, path_obj = write_config_file(data)
        try:
            with pytest.raises(ValueError, match="Duplicate provider identity keys"):
                load_config(path)
        finally:
            clean_config_file(path)
