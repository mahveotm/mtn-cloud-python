"""Models for MTN Cloud storage volumes."""

from typing import Any

from pydantic import Field

from mtn_cloud.models.base import Resource


class StorageVolume(Resource):
    """
    MTN Cloud storage volume.

    Represents a block storage volume that can be attached to instances.
    """

    description: str | None = Field(default=None)

    size: int | None = Field(default=None, alias="maxStorage", description="Size in bytes")
    size_gb: int | None = Field(default=None, description="Size in GB")

    storage_type: dict[str, Any] | None = Field(default=None, alias="storageType")
    volume_type: str | None = Field(default=None, alias="volumeType")

    status: str | None = Field(default=None, description="Volume status")

    instance_id: int | None = Field(default=None, alias="instanceId")
    device_name: str | None = Field(default=None, alias="deviceName")

    root_volume: bool = Field(default=False, alias="rootVolume")

    datastore: dict[str, Any] | None = Field(default=None)
    datastore_id: str | None = Field(default=None, alias="datastoreId", coerce_numbers_to_str=True)

    zone: dict[str, Any] | None = Field(default=None)

    external_id: str | None = Field(default=None, alias="externalId")

    uuid: str | None = None
    type: dict[str, Any] | None = None
    storage_server: dict[str, Any] | None = Field(None, alias="storageServer")
    storage_group: dict[str, Any] | None = Field(None, alias="storageGroup")
    multi_attach: bool | None = Field(None, alias="isMultiAttach")
    removable: bool | None = None
    resizeable: bool | None = None
    encrypted: bool | None = Field(None, alias="isEncrypted")
    ref_id: int | None = Field(None, alias="refId")
    ref_type: str | None = Field(None, alias="refType")
    controller_id: int | None = Field(None, alias="controllerId")
    controller: Any = None

    @property
    def type_code(self) -> str | None:
        """Storage type code as reported by the storage volume endpoint."""
        return (self.type or {}).get("code") or (self.storage_type or {}).get("code")

    @property
    def size_gib(self) -> int | None:
        """Whole GiB when the console provides an exact capacity in bytes."""
        if self.size is None or self.size % (1 << 30):
            return None
        return self.size // (1 << 30)

    @property
    def independent(self) -> bool:
        return (
            "root_volume" in self.model_fields_set
            and not self.root_volume
            and self.multi_attach is False
            and bool((self.storage_server or {}).get("id"))
        )

    @property
    def detached(self) -> bool:
        return (
            self.independent
            and self.status in ("available", "provisioned")
            and {"ref_id", "controller", "controller_id"} <= self.model_fields_set
            and not self.ref_type
            and self.ref_id is None
            and self.controller is None
            and self.controller_id is None
            and not self.is_attached
        )

    @property
    def is_attached(self) -> bool:
        """Check if volume is attached to an instance."""
        return (
            self.instance_id is not None
            or self.ref_id is not None
            or self.controller_id is not None
            or self.controller is not None
        )


# Backwards-compatible name retained for earlier SDK versions.
Volume = StorageVolume


class StorageVolumeType(Resource):
    """Block storage type reported by MTN."""

    code: str | None = None
    category: str | None = None
    enabled: bool | None = None


class StorageServer(Resource):
    """A visible storage server or an eligible block server option."""

    code: str | None = None
    status: str | None = None


class Datastore(Resource):
    """A datastore in the visible storage inventory."""

    code: str | None = None
    active: bool | None = None
    status: str | None = None
    storage_size: int | None = Field(None, alias="storageSize")
    free_space: int | None = Field(None, alias="freeSpace")
