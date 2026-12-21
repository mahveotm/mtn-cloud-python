"""Apply client defaults only to calls which support each option."""

from __future__ import annotations

from dataclasses import dataclass

from mtn_cloud.config import MTNCloudConfig
from mtn_cloud.http import HTTPClient


class _Omitted(str):
    """Distinguish an omitted legacy string parameter from an explicit empty string."""


OMITTED: str = _Omitted("")


@dataclass(frozen=True)
class _Scope:
    group: str | int | None
    cloud_id: int | None
    resource_pool: str | int | None
    availability_zone: str | None


def _config(http: HTTPClient) -> MTNCloudConfig | None:
    config = getattr(http, "config", None)
    return config if isinstance(config, MTNCloudConfig) else None


def scope_defaults(
    http: HTTPClient,
    *,
    group: str | int | None = None,
    cloud_id: int | None = None,
    resource_pool: str | int | None = None,
    availability_zone: str | None = None,
) -> _Scope:
    config = _config(http)
    if config is not None:
        if group is None:
            group = config.group
        if cloud_id is None:
            cloud_id = config.cloud_id
        if resource_pool is None:
            resource_pool = (
                config.resource_pool if config.resource_pool is not None else config.project
            )
        if availability_zone is None:
            availability_zone = config.availability_zone
    return _Scope(group, cloud_id, resource_pool, availability_zone)


def merge_labels(http: HTTPClient, labels: list[str] | None) -> list[str] | None:
    config = _config(http)
    if config is None or not config.default_labels:
        return labels
    return config.effective_labels(labels)


def merge_tags(http: HTTPClient, tags: dict[str, str] | None) -> dict[str, str] | None:
    config = _config(http)
    if config is None or not config.default_tags:
        return tags
    return config.effective_tags(tags)
