"""Regression checks for billable workflows and cluster maintenance."""

import pytest

from mtn_cloud.exceptions import MTNCloudError
from mtn_cloud.models.catalog import BoostCacheOrder
from mtn_cloud.resources.catalog import CatalogOrderResource
from mtn_cloud.resources.kubernetes import KubernetesResource


def test_catalog_previews_without_disclosing_credentials_and_never_replays(mock_http):
    orders = CatalogOrderResource(mock_http)
    mock_http.config.placement_policy = None
    mock_http.config.require_verified_catalog_price = False
    product = {
        "id": 9,
        "code": "Valkey01",
        "name": "Cache",
        "type": "workflow",
        "context": "appliance",
        "enabled": True,
    }
    fields = {
        "group-vpn": "group",
        "cloud": "cloud",
        "resourcepool": "resourcePool",
        "name": "text",
        "plan": "select",
        "valkeyVersion": "select",
        "networks": "networkManager",
        "volumes": "diskManager",
        "adminUsername": "text",
        "adminPassword": "password",
    }
    reads = {
        "/groups": {"groups": [{"id": 1, "name": "site", "cloudIds": [2]}]},
        "/options/zonePools": {"data": [{"id": 3, "name": "dev"}]},
        "/instances": {"instances": []},
        "/networks/4": {
            "network": {"id": 4, "site": {"id": 1}, "zone": {"id": 2}, "zonePool": {"id": 3}}
        },
        "/catalog-item-types": {"catalogItemTypes": [product]},
        "/catalog/types/9": {
            "catalogItemType": {
                "id": 9,
                "optionTypes": [
                    {"id": i, "fieldName": k, "type": t}
                    for i, (k, t) in enumerate(fields.items(), 1)
                ],
            }
        },
        "/options/list": {
            "data": [{"name": "Small", "value": 50}, {"name": "Latest", "value": "7"}]
        },
    }
    mock_http.get.side_effect = lambda path, **kwargs: reads[path]
    mock_http.post.return_value = {"order": {"items": []}}
    request = BoostCacheOrder(
        name="cache",
        group="site",
        project="dev",
        network_id=4,
        plan="Small",
        root_volume_size=20,
        version="Latest",
        admin_username="user",
        admin_password=" synthetic ",
    )
    preview = orders.preview(request)
    mock_http.post.assert_not_called()
    assert preview.plan_id == 50 and preview.version == "7"
    assert "synthetic" not in repr(request) + preview.model_dump_json()
    with (
        pytest.warns(UserWarning, match="unverified"),
        pytest.raises(MTNCloudError, match="unknown"),
    ):
        orders.submit(request, confirm_billable=True, expected=preview)
    mock_http.post.assert_called_once()
    assert "synthetic" not in repr(mock_http.get.call_args_list)
    assert mock_http.post.call_args.kwargs["sensitive"]
    config = mock_http.post.call_args.kwargs["json"]["order"]["items"][0]["config"]
    assert config["adminPassword"] == " synthetic "


def test_kubernetes_upgrade_verifies_target_and_skips_completed_change(mock_http):
    clusters = KubernetesResource(mock_http)
    original = {
        "id": 7,
        "name": "test",
        "type": {"code": "kubernetes-cluster"},
        "uuid": "pinned",
        "managed": True,
        "status": "ok",
        "serviceVersion": "v1",
    }
    updated = {"cluster": {**original, "serviceVersion": "v2"}}
    mock_http.get.side_effect = [
        {"cluster": original},
        {"updateDefinitions": [{"id": 8, "updateVersion": "v2"}]},
        updated,
        updated,
    ]
    mock_http.post.return_value = {"success": True}
    for _ in range(2):
        result = clusters.upgrade(
            7, uuid="pinned", current_version="v1", update_id=8, target_version="v2", confirm=True
        )
        assert result.service_version == "v2"
    mock_http.post.assert_called_once_with(
        "/clusters/7/execute-update", json={"updateDefinitionId": 8}, sensitive=True
    )
