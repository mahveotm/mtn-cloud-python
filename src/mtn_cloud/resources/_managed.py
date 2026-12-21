"""Shared validation for managed resources with a named JSON envelope."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, TypeVar

from pydantic import SecretStr, ValidationError

from mtn_cloud.exceptions import MTNCloudError
from mtn_cloud.models.base import Resource
from mtn_cloud.resources.base import BaseResource

T = TypeVar("T", bound=Resource)


def positive_id(value: int) -> int:
    if type(value) is not int or value < 1:
        raise ValueError("Expected a positive integer ID.")
    return value


def unique_ids(values: Iterable[int]) -> list[int]:
    ids = [positive_id(i) for i in values]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate IDs are not allowed.")
    return ids


def references(values: Iterable[int] | None) -> list[dict[str, int]] | None:
    if values is None:
        return None
    return [{"id": i} for i in unique_ids(values)]


def secret(value: str | SecretStr) -> str:
    plain = value.get_secret_value() if isinstance(value, SecretStr) else value
    if not isinstance(plain, str) or not plain:
        raise ValueError("A nonempty secret is required.")
    return plain


def fields(**values: Any) -> dict[str, Any]:
    """Omit unspecified fields. Preserve explicit false, zero and empty collections."""
    return {key: value for key, value in values.items() if value is not None}


class ManagedResource(BaseResource[T]):
    """Managers whose CRUD responses contain a single envelope with a numeric ID."""

    def _parse_item(self, data: dict[str, Any]) -> T:
        try:
            result = super()._parse_item(data)
        except ValidationError:
            # A failed validation can include an entire record with write-only fields.
            raise MTNCloudError(f"Invalid {self._name} response.") from None
        if result.id < 1:
            raise MTNCloudError(f"Invalid {self._name} ID.")
        return result

    def _parse_list(self, data: dict[str, Any]) -> list[T]:
        try:
            return super()._parse_list(data)
        except ValidationError:
            raise MTNCloudError(f"Invalid {self._name} list response.") from None

    def get(self, resource_id: int) -> T:
        item = super().get(positive_id(resource_id))
        return self._check_id(item, resource_id)

    def _check_id(self, item: T, resource_id: int) -> T:
        if item.id != resource_id:
            raise MTNCloudError(f"Unexpected ID in {self._name} response.")
        return item

    def get_by_name(self, name: str) -> T:
        """Find an exact, unique match across all pages."""
        return self._get_exact(name)

    def _payload(self, body: dict[str, Any]) -> dict[str, Any]:
        if not body:
            raise ValueError(f"Specify at least one {self._name} field.")
        for key in ("name", "username", "authority"):
            if key in body and not body[key].strip():
                raise ValueError(f"{key} cannot be blank.")
        return {self._item_key: body}

    def _add(self, body: dict[str, Any]) -> T:
        return self._create(self._payload(body))

    def _change(self, resource_id: int, body: dict[str, Any]) -> T:
        item = self._update(positive_id(resource_id), self._payload(body))
        return self._check_id(item, resource_id)

    def delete(self, resource_id: int) -> bool:
        """Submit deletion by ID. Returns true on acceptance."""
        return self._delete(positive_id(resource_id))
