import pytest

from mtn_cloud.exceptions import MTNCloudError
from mtn_cloud.models.catalog import CatalogReceipt

CLUSTER = {
    "id": 7,
    "name": "app",
    "type": {"code": "kubernetes-cluster"},
    "uuid": "pin",
    "managed": True,
    "status": "ok",
    "serviceVersion": "v1",
    "site": {"id": 1},
    "zone": {"id": 2},
}
GROUP = {"id": 2, "name": "workers", "minNodes": 1, "maxNodes": 3}


def test_inventory_and_sensitive_kubeconfig(sdk, mock_http):
    detail = {"cluster": CLUSTER}
    mock_http.get.side_effect = [
        {"clusters": [CLUSTER, {"id": 3}]},
        detail,
        {"updateDefinitions": [{"id": 8, "updateVersion": "v2"}]},
        detail,
        detail,
        {"serviceAccess": "***"},
        detail,
        {"serviceAccess": "private"},
    ]
    k = sdk.kubernetes
    assert [c.id for c in k.list(exact_name="app")] == [7]
    assert k.get(7, include_updates=True).available_updates == {8: "v2"}
    with pytest.raises(ValueError, match="UUID"):
        k.kubeconfig(7, uuid="other")
    with pytest.raises(MTNCloudError, match="redacted"):
        k.kubeconfig(7, uuid="pin")
    assert k.kubeconfig(7, uuid="pin").get_secret_value() == "private"
    mock_http.get.assert_called_with("/clusters/7/api-config", sensitive=True)


def test_autoscaler_checks_identity_on_readback(sdk, mock_http):
    def configure(**changes):
        args = {
            "uuid": "pin",
            "current_version": "v1",
            "group": "workers",
            "min_nodes": 1,
            "max_nodes": 3,
            "confirm": True,
        }
        return sdk.kubernetes.configure_autoscaler(7, **(args | changes))

    with pytest.raises(ValueError, match="confirmation"):
        configure(confirm=False)
    with pytest.raises(ValueError, match="minimum"):
        configure(max_nodes=0)
    initial = {"cluster": dict(CLUSTER, autoScalerGroups=[])}
    updated = {"cluster": dict(CLUSTER, autoScalerGroups=[GROUP], autoScalerEnabled=True)}
    mock_http.get.side_effect = [{"cluster": CLUSTER}, initial, updated, updated, updated]
    mock_http.post.return_value = {"success": True}
    with pytest.raises(MTNCloudError, match="unique"):
        configure()
    assert configure().autoscaler_enabled
    with pytest.raises(MTNCloudError, match="identity"):
        configure(group="new")
    with pytest.raises(MTNCloudError, match="version"):
        configure(current_version="other")
    mock_http.post.assert_called_once()


def test_delivery_keeps_original_roles_through_scaling(sdk, mock_http):
    receipt = CatalogReceipt(
        id=8,
        product_id=9,
        product_code="K8S",
        name="app",
        group_id=1,
        cloud_id=2,
        project_id=3,
        network_id=4,
        plan_id=5,
        masters=1,
        workers=0,
        volumes_gib=[20],
        security_group_ids=[6],
    )
    nodes = [{"id": 11, "computeServerType": {"nodeType": "kube-master"}}]
    cluster = dict(CLUSTER, servers=nodes, autoScalerEnabled=True, autoScalerGroups=[GROUP])
    reads = {
        "/catalog/items/8": {
            "item": {"id": 8, "type": {"id": 9}, "execution": {"id": 10, "status": "complete"}}
        },
        "/job-executions/10": {
            "jobExecution": {
                "id": 10,
                "status": "success",
                "process": {"status": "complete", "clusterId": 7},
            }
        },
        "/clusters/7": {"cluster": cluster},
        "/networks/4": {
            "network": {"id": 4, "site": {"id": 1}, "zone": {"id": 2}, "zonePool": {"id": 3}}
        },
    }
    for i in [11, 12]:
        reads[f"/servers/{i}"] = {
            "server": {
                "id": i,
                "zoneId": 2,
                "siteId": 1,
                "resourcePoolId": "pool-3",
                "interfaces": [{"network": {"id": 4}}],
            }
        }
    mock_http.get.side_effect = lambda path, **kw: reads[path]

    def verify(previous=None):
        return sdk.kubernetes.verify(receipt, execution_id=10, previous=previous)

    first = verify()
    assert first.status == "running"
    nodes.append({"id": 12, "computeServerType": {"nodeType": "kube-worker"}})
    assert verify(first).status == "scaled"
    cluster["autoScalerEnabled"] = False
    assert verify(first).status == "drifted"
    reads["/servers/12"]["server"]["zoneId"] = 3
    with pytest.raises(MTNCloudError, match="placement"):
        verify(first)


def test_upgrade_rechecks_offered_version_and_releases_lock_after_error(sdk, mock_http):
    def upgrade():
        return sdk.kubernetes.upgrade(
            7, uuid="pin", current_version="v1", target_version="v2", update_id=2, confirm=True
        )

    current = {"cluster": CLUSTER}
    mock_http.get.side_effect = [
        {"cluster": dict(CLUSTER, uuid="replacement")},
        {"cluster": dict(CLUSTER, status="updating")},
        current,
        {"updateDefinitions": []},
        current,
        {"updateDefinitions": [{"id": 2, "updateVersion": "v2"}]},
    ]
    with pytest.raises(MTNCloudError, match="original"):
        upgrade()
    with pytest.raises(ValueError, match="healthy"):
        upgrade()
    with pytest.raises(ValueError, match="offered"):
        upgrade()
    mock_http.post.return_value = {"success": False}
    with pytest.raises(MTNCloudError, match="unconfirmed"):
        upgrade()
    mock_http.post.assert_called_once()
