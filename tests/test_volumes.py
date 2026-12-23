"""Identity and lifecycle checks for detached storage."""

import pytest

from mtn_cloud.exceptions import MTNCloudError, NotFoundError, ResourceConflictError
from mtn_cloud.models.volume import StorageVolume

GIB = 1024**3


@pytest.fixture
def disk():
    return {
        "id": 1,
        "name": "data",
        "uuid": "disk",
        "maxStorage": GIB,
        "status": "available",
        "type": {"code": "block"},
        "storageServer": {"id": 2},
        "rootVolume": False,
        "isMultiAttach": False,
        "removable": True,
        "resizeable": True,
        "refId": None,
        "controller": None,
        "controllerId": None,
    }


def test_provision_and_grow(sdk, mock_http, disk):
    mock_http.get.side_effect = [
        {"data": [{"id": 2}]},
        {"storageVolumeTypes": [{"id": 4, "code": "block", "category": "volume", "enabled": True}]},
        {"storageVolume": disk},
        {"storageVolume": disk},
        {"storageVolume": dict(disk, maxStorage=2 * GIB)},
    ]
    mock_http.post.return_value = {"storageVolume": disk}
    volume = sdk.volumes.create("data", type_code="block", size_gb=1, storage_server_id=2)
    assert volume.type_code == "block" and volume.size_gib == 1
    assert mock_http.post.call_args.kwargs["json"]["storageVolume"]["maxStorage"] == GIB
    assert sdk.volumes.grow(volume, size_gb=2).size_gib == 2
    mock_http.put.assert_called_once_with("/storage-volumes/1/resize", json={"maxStorage": 2 * GIB})


def test_delete_rechecks_identity_and_confirms_absence(sdk, mock_http, disk):
    v = StorageVolume(**disk)
    mock_http.get.side_effect = [
        {"storageVolume": dict(disk, uuid="replacement")},
        {"storageVolume": dict(disk, refId=8)},
        {"storageVolume": disk},
        NotFoundError("gone"),
        {"storageVolumes": []},
    ]
    with pytest.raises(ValueError, match="Confirm"):
        sdk.volumes.delete(v, delete_volume_id=2)
    for reason in ("identity", "detached"):
        with pytest.raises(ResourceConflictError, match=reason):
            sdk.volumes.delete(v, delete_volume_id=1)
    mock_http.delete.assert_not_called()
    assert sdk.volumes.delete(v, delete_volume_id=1)
    mock_http.delete.assert_called_once_with("/storage-volumes/1", params=None)


def test_bad_timeout_never_deletes(sdk, mock_http, disk):
    mock_http.get.return_value = {"storageVolume": disk}
    with pytest.raises(ValueError, match="timeout"):
        sdk.volumes.delete(StorageVolume(**disk), delete_volume_id=1, timeout=0)
    mock_http.delete.assert_not_called()


def test_missing_detail_does_not_imply_absence(sdk, mock_http, disk):
    mock_http.get.side_effect = [NotFoundError("missing"), {"storageVolumes": [disk]}]
    with pytest.raises(MTNCloudError, match="visible"):
        sdk.volumes.exists(1)


def test_attachment_requires_stopped_server_and_verifies_disk(sdk, mock_http, disk):
    v = StorageVolume(**disk)

    def server(*extra, power="off"):
        return {
            "server": {
                "id": 3,
                "computeServerType": {"code": "morpheusVm"},
                "powerState": power,
                "volumes": [{"id": 2, "uuid": "root", "rootVolume": True}, *extra],
            }
        }

    detail = {"storageVolume": disk}
    mock_http.get.side_effect = [
        detail,
        server(power="on"),
        detail,
        server(),
        server(disk),
        detail,
        server(disk),
        detail,
        server(disk),
        server(),
        server(dict(disk, uuid="other")),
    ]
    mock_http.put.return_value = {"success": True}
    with pytest.raises(MTNCloudError, match="stopped"):
        sdk.volumes.attach(v, server_id=3)
    assert sdk.volumes.attach(v, server_id=3)
    assert not sdk.volumes.attach(v, server_id=3)
    assert sdk.volumes.detach(v, server_id=3)
    assert [c.args[0] for c in mock_http.put.call_args_list] == [
        "/servers/3/volumes/1/attach",
        "/servers/3/volumes/1/detach",
    ]
    with pytest.raises(ResourceConflictError):
        sdk.volumes.attached(v, server_id=3)
