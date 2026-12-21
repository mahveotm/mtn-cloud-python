# Block volumes

For disks that belong to a VM, use [instance attachments](instances.md#explicit-vm-placement). For independent block volumes, first check tenant eligibility.

```python
servers = cloud.storage_servers.eligible()
types = [
    t for t in cloud.volume_types.iter_all()
    if t.enabled and t.category == "volume"
]
print([(s.id, s.name) for s in servers])
print([(t.id, t.code) for t in types])
```

An empty server list means this account has no visible eligible block storage server. General discovery uses `storage_servers`, `datastores`, `volume_types` and `volumes`. Each supports `list`, `iter_all` and `get`. Use `volume_types.get_by_code` for a unique type.

## Create and attach

The following calls allocate storage and can incur charges. Supply the IDs from your own inventory. An attachment uses the HVM **server ID**, which can differ from the VM instance ID. Stop the server first.

```python
volume = cloud.volumes.create(
    "reports-data", type_code=type_code, storage_server_id=storage_server_id,
    size_gb=40,
)
cloud.volumes.attach(volume, server_id=server_id)
print(cloud.volumes.attached(volume, server_id=server_id))
```

`size_gb` takes whole GiB. `StorageVolume.size` reports bytes. `size_gib` gives the exact whole GiB value when available. Use `cloud.volumes.get_by_name(name)` and `cloud.volume_types.get_by_name(name)` for unique exact matches. Creation can also specify `storage_group_id`. Keep the returned volume to pin its UUID, type and placement. If an operation times out, inspect the current inventory and server membership before retrying.

## Grow or remove

Use `detach(volume, server_id=...)` on a stopped server. Confirm that `volumes.get(volume.id).detached` is true. Pass the original volume to `grow(volume, size_gb=80)` and retain the returned object with its new size. An existing disk can only grow.

`delete(volume, delete_volume_id=approved_id)` permanently removes a detached, removable volume with matching identity and size. Obtain `approved_id` independently and verify the backup before deletion. A detail 404 is checked against the complete volume list. The manager refuses changes to root disks and multi-attach volumes. Filesystem creation, mounting and expansion remain guest operating system tasks.
