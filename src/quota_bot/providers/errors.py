"""Error types for quota-bot providers."""

from __future__ import annotations


class ProviderError(Exception):
    """Base error for provider operations.

    Message is sanitized — no passwords, tokens, or secrets are included.
    """


class Unsupported2FAError(ProviderError):
    """2FA is required but not supported in v1."""
