"""Read-only discovery and project-scoped resource lookups."""

import pytest

from mtn_cloud.exceptions import MTNCloudError, NotFoundError
from mtn_cloud.resources.instances import InstancesResource
from mtn_cloud.resources.networks import NetworksResource
from mtn_cloud.resources.projects import ProjectsResource


def test_project_inventory_requires_a_known_cloud_and_complete_response(mock_http):
    projects = ProjectsResource(mock_http)
    site = {"group": {"id": 3, "name": "east", "cloudIds": [4, 5]}}
    duplicate_names = {"data": [{"id": 7, "name": "app"}, {"id": 8, "name": "app"}]}
    mock_http.get.side_effect = [
        site,
        duplicate_names,
        site,
        duplicate_names,
        site,
        site,
        {},
        site,
        {"data": []},
        site,
        {
            "data": [
                {"isGroup": True, "name": "Heading"},
                {"id": 7, "name": "app", "value": "pool-7"},
            ]
        },
    ]
    with pytest.raises(ValueError, match="ambiguous"):
        projects.get_by_name("app", group=3, cloud_id=5)
    assert projects.get(8, group=3, cloud_id=5).code == "pool-8"
    with pytest.raises(ValueError, match="cloud_id"):
        projects.list(group=3)
    with pytest.raises(MTNCloudError, match="options"):
        projects.list(group=3, cloud_id=5)
    assert projects.list(group=3, cloud_id=5) == []
    project = projects.get_by_name("app", group=3, cloud_id=5)
    assert (project.id, project.code, project.group_id, project.cloud_id) == (7, "pool-7", 3, 5)
    mock_http.get.assert_called_with(
        "/options/zonePools", params={"groupId": 3, "cloudId": 5, "provisionTypeCode": "openstack"}
    )


def test_exact_lookup_checks_project_membership(mock_http):
    mock_http.get.return_value = {
        "instances": [
            {"id": 1, "name": "web-old", "config": {"resourcePoolId": "pool-7"}},
            {"id": 2, "name": "web", "config": {"resourcePoolId": "pool-6"}},
            {"id": 3, "name": "web", "config": {"resourcePoolId": "pool-7"}},
        ]
    }
    assert InstancesResource(mock_http).get_by_name("web", project_id=7).id == 3
    mock_http.get.return_value = {
        "networks": [
            {"id": 1, "name": "private"},
            {"id": 2, "name": "private", "zonePool": {"id": 7}},
        ]
    }
    networks = NetworksResource(mock_http)
    assert networks.get_by_name("private", project_id=7).id == 2
    with pytest.raises(NotFoundError):
        networks.get_by_name("private", project_id=6)


def test_multicloud_discovery_and_numeric_codes(sdk, mock_http):
    mock_http.get.side_effect = [
        {"group": {"id": 1, "cloudIds": [2, 3]}},
        {"data": [{"name": "Heading"}, {"id": 8, "name": "web", "value": "8"}]},
        {"data": [{"id": 4, "name": "api"}]},
    ]
    rows = sdk.projects.discover(group=1, name_regex="web|api")
    assert [(p.cloud_id, p.code) for p in rows] == [(3, "pool-4"), (2, "pool-8")]


def test_project_options_require_consistent_ids(sdk, mock_http):
    site = {"group": {"id": 1, "cloudIds": [2]}}
    mock_http.get.side_effect = [
        site,
        {"data": [{"id": 1, "value": "pool-2"}]},
        site,
        {"data": [{"id": 1}, {"id": 1}]},
        site,
        {"data": [{"value": "pool-2"}]},
    ]
    for reason in ("match", "Duplicate", "missing"):
        with pytest.raises(MTNCloudError, match=reason):
            sdk.projects.list(group=1)
