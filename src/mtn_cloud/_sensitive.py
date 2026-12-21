"""Shared handling of secret fields in API responses and catalog selectors."""

from typing import Any

_SENSITIVE_KEY_FRAGMENTS = (
    "accesskey",
    "accesstoken",
    "apikey",
    "authorization",
    "cookie",
    "credential",
    "password",
    "passwd",
    "privatekey",
    "passphrase",
    "certificate",
    "keyfile",
    "certfile",
    "kubeconfig",
    "secret",
    "token",
)


def is_sensitive_key(key: Any) -> bool:
    """Return whether a mapping key conventionally contains secret material."""
    normalized = "".join(character for character in str(key).lower() if character.isalnum())
    return normalized == "key" or any(
        fragment in normalized for fragment in _SENSITIVE_KEY_FRAGMENTS
    )


def without_secrets(value: Any) -> Any:
    """Retain public configuration without copying returned credentials."""
    if isinstance(value, dict):
        return {k: without_secrets(v) for k, v in value.items() if not is_sensitive_key(k)}
    if isinstance(value, list):
        return [without_secrets(v) for v in value]
    return value
