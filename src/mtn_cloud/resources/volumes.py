"""Independent block storage and HVM disk attachments."""

from __future__ import annotations

from typing import Any

from mtn_cloud.exceptions import MTNCloudError, NotFoundError, ResourceConflictError
from mtn_cloud.models.volume import Datastore, StorageServer, StorageVolume, StorageVolumeType
from mtn_cloud.resources.base import BaseResource, validate_polling, wait_for

GIB = 1 << 30


class StorageServersResource(BaseResource[StorageServer]):
    _path, _list_key, _item_key = "/storage-servers", "storageServers", "storageServer"
    _model, _name = StorageServer, "storage server"

    def eligible(self) -> list[StorageServer]:
        """Only these servers may host independent block volumes."""
        rows = self._http.get("/options/storageServers", params={"createType": "block"}).get("data")
        if not isinstance(rows, list):
            raise MTNCloudError("Missing eligible block storage server inventory")
        return [StorageServer.model_validate(row) for row in rows]


class DatastoresResource(BaseResource[Datastore]):
    _path, _list_key, _item_key = "/data-stores", "datastores", "datastore"
    _model, _name = Datastore, "datastore"
    _accept_single_item_list = True


class VolumeTypesResource(BaseResource[StorageVolumeType]):
    _path, _list_key, _item_key = "/storage-volume-types", "storageVolumeTypes", "storageVolumeType"
    _model, _name = StorageVolumeType, "storage volume type"

    def get_by_name(self, name: str) -> StorageVolumeType:
        return self._get_exact(name)

    def get_by_code(self, code: str) -> StorageVolumeType:
        return self._get_exact(code, field="code")


class VolumesResource(BaseResource[StorageVolume]):
    """Use volume objects as mutation inputs to pin the observed UUID and size."""

    _path, _list_key, _item_key = "/storage-volumes", "storageVolumes", "storageVolume"
    _model, _name = StorageVolume, "volume"

    def get_by_name(self, name: str) -> StorageVolume:
        return self._get_exact(name)

    def get(self, resource_id: int) -> StorageVolume:
        try:
            volume = super().get(resource_id)
        except NotFoundError:
            if any(row.id == resource_id for row in self.iter_all()):
                raise MTNCloudError(
                    f"Volume {resource_id} is visible but detail is unavailable"
                ) from None
            raise
        if volume.id != resource_id or resource_id <= 0:
            raise MTNCloudError("Unexpected volume identity")
        return volume

    def _verified(self, expected: StorageVolume) -> StorageVolume:
        v = self.get(expected.id)
        if (
            not v.independent
            or not v.uuid
            or not v.size
            or not v.name
            or not (v.type or {}).get("code")
            or any(
                (
                    v.id != expected.id,
                    v.uuid != expected.uuid,
                    v.name != expected.name,
                    (v.type or {}).get("code") != (expected.type or {}).get("code"),
                    (v.storage_server or {}).get("id") != (expected.storage_server or {}).get("id"),
                    (v.storage_group or {}).get("id") != (expected.storage_group or {}).get("id"),
                )
            )
        ):
            raise ResourceConflictError("Cannot verify independent data volume identity")
        return v

    def _wait(self, expected: StorageVolume, timeout: float) -> StorageVolume:
        def ready(v: StorageVolume) -> bool:
            if v.status in ("error", "failed"):
                raise MTNCloudError(f"Volume {v.id} entered {v.status}")
            return v.detached and v.size == expected.size

        return wait_for(
            lambda: self._verified(expected),
            ready,
            timeout=timeout,
            description=f"volume {expected.id} to become available",
        )

    def create(
        self,
        name: str,
        *,
        type_code: str,
        size_gb: int,
        storage_server_id: int,
        storage_group_id: int | None = None,
        timeout: float = 600,
    ) -> StorageVolume:
        """Create a detached volume. Size is expressed in whole GiB."""
        validate_polling(timeout)
        if (
            not name.strip()
            or type(size_gb) is not int
            or size_gb <= 0
            or storage_server_id <= 0
            or storage_group_id is not None
            and storage_group_id <= 0
        ):
            raise ValueError("Specify a name, positive GiB size and positive storage IDs")
        if not any(
            s.id == storage_server_id for s in StorageServersResource(self._http).eligible()
        ):
            raise ValueError("No matching eligible block storage server in this tenant")
        kind = VolumeTypesResource(self._http).get_by_code(type_code)
        if not kind.enabled or kind.category != "volume":
            raise ValueError("Choose an enabled storage volume type")
        body: dict[str, Any] = {
            "name": name,
            "type": type_code,
            "maxStorage": size_gb * GIB,
            "storageServer": {"id": storage_server_id},
        }
        if storage_group_id:
            body["storageGroup"] = {"id": storage_group_id}
        row = self._http.post(self._path, json={"storageVolume": body}).get("storageVolume", {})
        if not row.get("id") or not row.get("uuid") or row.get("name") != name:
            raise MTNCloudError("Volume creation unconfirmed. Inspect inventory before retrying.")
        expected = StorageVolume.model_validate(
            {**body, "id": row["id"], "uuid": row["uuid"], "type": {"code": type_code}}
        )
        return self._wait(expected, timeout)

    def grow(self, volume: StorageVolume, *, size_gb: int, timeout: float = 600) -> StorageVolume:
        validate_polling(timeout)
        current = self._verified(volume)
        if (
            type(size_gb) is not int
            or not current.detached
            or not current.resizeable
            or not current.size
            or current.size != volume.size
            or size_gb * GIB <= current.size
        ):
            raise ValueError(
                "Growth requires an unchanged detached resizeable volume and a larger GiB size"
            )
        self._http.put(f"{self._path}/{volume.id}/resize", json={"maxStorage": size_gb * GIB})
        return self._wait(volume.model_copy(update={"size": size_gb * GIB}), timeout)

    def delete(self, volume: StorageVolume, *, delete_volume_id: int, timeout: float = 600) -> bool:
        """Require separate confirmation before permanently removing a detached disk."""
        validate_polling(timeout)
        if (
            type(delete_volume_id) is not int
            or delete_volume_id <= 0
            or delete_volume_id != volume.id
        ):
            raise ValueError("Confirm deletion with the matching delete_volume_id")
        current = self._verified(volume)
        if not current.detached or not current.removable or current.size != volume.size:
            raise ResourceConflictError(
                "Cannot prove a detached removable volume with unchanged size"
            )
        self._delete(volume.id)
        wait_for(
            lambda: self.exists(volume.id),
            lambda found: not found,
            timeout=timeout,
            description=f"deletion of volume {volume.id}",
        )
        return True

    def attached(
        self, volume: StorageVolume, *, server_id: int, require_stopped: bool = False
    ) -> bool:
        """Compare ID and UUID against a complete HVM server disk inventory."""
        server = self._http.get(f"/servers/{server_id}", sensitive=True).get("server", {})
        rows = server.get("volumes") or []
        if (
            server_id <= 0
            or server.get("id") != server_id
            or (server.get("computeServerType") or {}).get("code") != "morpheusVm"
            or require_stopped
            and server.get("powerState") != "off"
            or any(
                not row.get("id") or not row.get("uuid") or type(row.get("rootVolume")) is not bool
                for row in rows
            )
            or sum(row["rootVolume"] for row in rows) != 1
        ):
            raise MTNCloudError("Verify a stopped HVM server with complete disk inventory")
        matches = [row for row in rows if row["id"] == volume.id or row["uuid"] == volume.uuid]
        if not matches:
            return False
        if (
            len(matches) != 1
            or matches[0]["id"] != volume.id
            or matches[0]["uuid"] != volume.uuid
            or matches[0]["rootVolume"]
        ):
            raise ResourceConflictError("Ambiguous volume identity or root disk")
        return True

    def _link(self, volume: StorageVolume, server_id: int, attach: bool, timeout: float) -> bool:
        validate_polling(timeout)
        current = self._verified(volume)
        if current.status not in {"provisioned", "available"}:
            raise ResourceConflictError("Volume is not ready")
        if self.attached(volume, server_id=server_id, require_stopped=True) == attach:
            return False
        if attach and not current.detached:
            raise ResourceConflictError("Cannot confirm detached volume")
        action = "attach" if attach else "detach"
        result = self._http.put(
            f"/servers/{server_id}/volumes/{volume.id}/{action}",
            json={"rootVolume": False} if attach else None,
        )
        if result.get("success") is not True:
            raise MTNCloudError("Submission unconfirmed. Inspect server disks before retrying.")
        wait_for(
            lambda: self.attached(volume, server_id=server_id),
            lambda present: present == attach,
            timeout=timeout,
            description=f"{action} volume {volume.id} on server {server_id}",
        )
        return True

    def attach(self, volume: StorageVolume, *, server_id: int, timeout: float = 600) -> bool:
        return self._link(volume, server_id, True, timeout)

    def detach(self, volume: StorageVolume, *, server_id: int, timeout: float = 600) -> bool:
        return self._link(volume, server_id, False, timeout)
