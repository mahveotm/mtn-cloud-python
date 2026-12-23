"""Test configuration, fixtures, and assertion helpers."""

from collections.abc import Mapping
from typing import Any
from unittest.mock import MagicMock

import pytest

from mtn_cloud import MTNCloud, MTNCloudConfig


def nested_value(data: Mapping[str, Any], path: str) -> Any:
    """Return a nested value from a dotted mapping/list path."""
    value: Any = data
    for key in path.split("."):
        if isinstance(value, list):
            value = value[int(key)]
        else:
            value = value[key]
    return value


@pytest.fixture
def mock_http():
    """Create a mocked resource HTTP client."""
    return MagicMock()


@pytest.fixture
def mock_config():
    """Create a test configuration."""
    return MTNCloudConfig(
        token="test-token-12345",
        url="https://test.cloud.mtn.ng",
        timeout=10,
        verify_ssl=True,
    )


@pytest.fixture
def sdk(mock_config, mock_http, monkeypatch):
    """Keep the real managers, authentication guards and locks. Mock only I/O."""
    with MTNCloud(config=mock_config) as client:
        for method in ("get", "post", "put", "delete", "verify_tenant"):
            monkeypatch.setattr(client._http, method, getattr(mock_http, method))
        yield client


@pytest.fixture
def immediate_polling(monkeypatch):
    """Each mocked read advances the workflow without a real delay."""
    monkeypatch.setattr("mtn_cloud.resources.base.time.sleep", lambda _: None)


@pytest.fixture
def managed_api(mock_http, sdk):
    """Model single-record endpoints that return the submitted envelope plus its ID."""

    def respond(path, *, json, **kwargs):
        ((key, row),) = json.items()
        return {key: dict(row, id=1)}

    mock_http.post.side_effect = mock_http.put.side_effect = respond
    return sdk


# Sample API responses for testing
SAMPLE_INSTANCE = {
    "id": 123,
    "name": "test-instance",
    "status": "running",
    "description": "Test instance",
    "instanceType": {"id": 1, "name": "MTN-CS10", "code": "MTN-CS10"},
    "plan": {"id": 6923, "name": "Small"},
    "ipAddress": "192.168.1.100",
    "dateCreated": "2024-01-15T10:30:00Z",
    "lastUpdated": "2024-01-15T12:00:00Z",
}

SAMPLE_INSTANCES_LIST = {
    "instances": [
        SAMPLE_INSTANCE,
        {
            "id": 124,
            "name": "test-instance-2",
            "status": "stopped",
            "ipAddress": "192.168.1.101",
        },
    ],
    "meta": {"total": 2},
}

SAMPLE_NETWORK = {
    "id": 298,
    "name": "test-network",
    "displayName": "test-network",
    "type": {"id": 8, "name": "OpenStack Network", "code": "openstackNetwork"},
    "zone": {"id": 1, "name": "MTNNG_CLOUD_AZ_1"},
    "cidr": "192.168.1.0/24",
    "gateway": "192.168.1.1",
    "active": True,
}

SAMPLE_GROUP = {
    "id": 1,
    "name": "MTNNG_CLOUD_AZ_1",
    "location": "Lagos",
    "active": True,
}

SAMPLE_CLOUD = {
    "id": 1,
    "name": "MTNNG_CLOUD_AZ_1",
    "code": "mtnng-az1",
    "zoneType": {"id": 999, "code": "openstack", "name": "OpenStack"},
    "cloudType": "openstack",
    "enabled": True,
}

SAMPLE_USER = {
    "id": 1,
    "username": "testuser",
    "email": "test@example.com",
    "firstName": "Test",
    "lastName": "User",
}
