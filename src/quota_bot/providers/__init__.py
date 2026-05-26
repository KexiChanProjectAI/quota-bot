"""Provider package for quota-bot."""

from __future__ import annotations

from quota_bot.providers.errors import ProviderError, Unsupported2FAError

__all__ = ["ProviderError", "Unsupported2FAError"]
