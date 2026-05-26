"""State persistence for alert engine."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile

from pydantic import BaseModel, Field


class AccountState(BaseModel):
    """Per-identity alert state."""

    is_low: bool = False
    last_low_alert_at: str | None = None  # ISO timestamp
    last_daily_reminder_date: str | None = None  # YYYY-MM-DD date
    last_recovery_at: str | None = None  # ISO timestamp
    consecutive_failures: int = 0  # repeated provider failure count


class AlertState(BaseModel):
    """Full state file model."""

    accounts: dict[str, AccountState] = Field(default_factory=dict)
    last_check_at: str | None = None  # ISO timestamp of last monitoring run


def load_state(path: str) -> AlertState:
    """Load alert state from JSON file.

    Args:
        path: Path to the state JSON file.

    Returns:
        AlertState instance, populated from the file.

    Raises:
        ValueError: If the file exists but contains invalid JSON or invalid schema.
    """
    if not os.path.exists(path):
        return AlertState()

    try:
        with open(path) as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        raise ValueError(f"State file at '{path}' contains invalid JSON: {e}") from e

    try:
        state = AlertState.model_validate(data)
    except Exception as e:
        raise ValueError(f"State file at '{path}' has invalid schema: {e}") from e

    return state


def save_state(state: AlertState, path: str) -> None:
    """Save alert state to JSON file using atomic write.

    Writes to a temp file first, then renames to target path.

    Args:
        state: AlertState to save.
        path: Target path for the state file.
    """
    dir_path = os.path.dirname(path)
    if dir_path:
        os.makedirs(dir_path, exist_ok=True)

    fd, tmp_path = tempfile.mkstemp(dir=dir_path or ".", suffix=".json")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(state.model_dump(mode="json"), f, indent=2)
        os.replace(tmp_path, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)
        raise
