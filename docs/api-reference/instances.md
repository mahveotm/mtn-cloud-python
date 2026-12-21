# Resource: `cloud.instances` (`InstancesResource`)

## Scoped discovery

Use `cloud.instances.discover(group=..., cloud_id=..., resource_pool=..., name_regex=...)` to filter across pages. It uses configured placement defaults and returns VMs ordered by name and ID. `cloud.instances.lookup(name="worker")` or `lookup(instance_id=42)` verifies the detail record in that scope. Ambiguous matches fail. The unscoped `list` and `get` methods remain available.

Read `vm.type_code`, `vm.layout_id`, `vm.resource_pool_id` and `vm.network_ids` for observed placement. Network IDs are primary first when MTN identifies the primary card. Mutation checks require enough evidence to verify every affected network.

### `list(max_results=None, offset=0, sort=None, direction=None, phrase=None, name=None, status=None, cloud_id=None, group_id=None, labels=None, **filters) -> list[Instance]`

- Endpoint: `GET /api/instances`
- Parameters:
    - Shared list args (see [API Reference](./index.md#shared-list-query-arguments))
    - `name`: exact name filter
    - `status`: status filter
    - `cloud_id`: mapped to query `zoneId`
    - `group_id`: mapped to query `siteId`
    - `labels`: list mapped to comma-delimited query `labels`
- Returns: `list[Instance]`
- Raises: common API exceptions

### `get(instance_id: int) -> Instance`

- Endpoint: `GET /api/instances/{instance_id}`
- Parameters:
    - `instance_id`: instance numeric ID
- Returns: `Instance`
- Raises: common API exceptions

### `get_by_name(name: str, *, project_id: int | None = None) -> Instance`

- Endpoint sequence:
    - `GET /api/instances?name=<name>` (paginated)
- Parameters:
    - `name`: instance name
    - `project_id`: require matching VM project membership
- Returns: `Instance`
- Raises:
    - common API exceptions
    - `NotFoundError` when no instance matches

### `create(name: str, *, cloud: str, type: str, group=..., layout: int, plan: int, resource_pool_id=..., description=None, environment=None, labels=None, tags=None, copies=1, layout_size=1, availability_zone=None, security_group="default", os_external_network_id=None, create_user=True, workflow_id=None, shutdown_days=None, expire_days=None, create_backup=None, security_groups=None, ports=None, volumes=None, network_interfaces=None, options=None) -> Instance`

- Endpoint sequence:
    - `GET /api/groups?name=<group>` (paginated) (resolve group name to `group_id`)
    - `POST /api/instances`
- Parameters:
    - Core fields (use configured defaults for `group` and `resource_pool_id` when available):
        - `name`: new instance name
        - `cloud`: cloud/zone name (example: `MTNNG_CLOUD_AZ_1`)
        - `type`: instance type code (example: `MTN-CS10`)
        - `group`: group/site name (resolved to ID)
        - `layout`: layout ID
        - `plan`: service plan ID
        - `resource_pool_id`: resource pool code (`"pool-214"`) or numeric ID (`214`); both normalize to the code. Discover with `list_resource_pools()` / `get_resource_pool()`
    - Optional metadata:
        - `description`, `environment`, `labels`, `tags`
    - Optional sizing/provisioning:
        - `copies`, `layout_size`
    - Optional MTN/OpenStack-specific provisioning:
        - `availability_zone`, `security_group`, `os_external_network_id`, `create_user`
    - Optional automation:
        - `workflow_id`, `shutdown_days`, `expire_days`, `create_backup`
    - Optional networking/storage details:
        - `security_groups`, `ports`, `volumes`, `network_interfaces`, `options`
- Returns: `Instance`
- Raises:
    - common API exceptions
    - `NotFoundError` when `group` cannot be resolved

### `provision(name: str, *, type: str, group=..., plan: str | int, resource_pool=None, cloud=None, cloud_id=None, availability_zone=None, security_group="default", wait=True, power_state=None, timeout=600, dry_run=False, network_id=None, additional_network_ids=(), data_volumes=None, install_agent=None, floating_ip_pool=None, **create_kwargs) -> Instance | dict`

Guided wrapper over `create()` that resolves IDs from names. The client can supply default values for `group`, `resource_pool`, `cloud_id` and `availability_zone`. Explicit inputs take precedence.

- Endpoint sequence:
    - `GET /api/groups?name=<group>` (resolve group → `cloud_ids`)
    - `GET /api/instance-types?code=<type>` (resolve `layout` via `default_layout_id`)
    - `GET /api/options/zonePools` (resolve the project, including numeric IDs)
    - `GET /api/instances/service-plans` (check the plan in the selected project, including numeric IDs)
    - `POST /api/instances`, then polls `GET /api/instances/{id}` when `wait=True`
- Parameters:
    - `type`: instance type code; its `default_layout_id` becomes `layout`
    - `group`: exact group name, optional when the client has a default group
    - `plan`: plan name (resolved against the live list) or numeric ID
    - `resource_pool`: pool name, code, or numeric ID. If omitted, the group's single pool is used; if it has several, a `ValidationError` lists them
    - `cloud`: cloud name, defaulting to the zone name or group name
    - `cloud_id`: required for multi-cloud groups
    - `wait`: block until running (default `True`)
    - `power_state`: optionally request `running`, `stopped` or `suspended` after readiness. Requires `wait=True`. A dry run only previews the creation payload.
    - `timeout`: max seconds to wait when `wait=True`
    - `dry_run`: return the resolved config dict instead of creating
    - `**create_kwargs`: forwarded to `create()` (labels, tags, volumes, network_interfaces, ports, …)
- Returns: the created `Instance` after any requested power change, or a config `dict` when `dry_run=True`
- Raises:
    - `NotFoundError` when the group or instance type can't be resolved
    - `ValidationError` when the plan or resource pool can't be resolved

### `update(instance_id: int, name=None, description=None, labels=None, *, environment=None, tags=None, apply_defaults=True) -> Instance`

- Endpoint: `PUT /api/instances/{instance_id}`
- Parameters:
    - `instance_id`: target instance ID
    - `name`: replacement name
    - `description`: replacement description
    - `labels`: replacement labels list
    - `apply_defaults`: defaults merge into supplied labels and tags. Set to `False` for exact replacement. Omit either field to keep its current value.
    - `environment` and `tags` replace the instance context and tag map when provided
- Returns: `Instance`
- Raises: common API exceptions

### `delete(instance_id: int, preserve_volumes=False, force=False, *, wait=False, timeout=600, recovery_protection=None) -> bool`

- Endpoint: `DELETE /api/instances/{instance_id}`
- Parameters:
    - `instance_id`: target instance ID
    - `preserve_volumes`: adds query `preserveVolumes=on`
    - `force`: adds query `force=on`
    - `wait=True` confirms removal by ID and skips a duplicate submission for a pending deletion
    - `recovery_protection` requires [signed recovery evidence](recovery.md) and waits for deletion
- Returns: `True` on successful deletion request
- Raises: common API exceptions

### `start(instance_id: int) -> Instance`

- Endpoint sequence:
    - `PUT /api/instances/{instance_id}/start`
    - `GET /api/instances/{instance_id}`
- Returns: refreshed `Instance`
- Raises: common API exceptions

### `stop(instance_id: int) -> Instance`

- Endpoint sequence:
    - `PUT /api/instances/{instance_id}/stop`
    - `GET /api/instances/{instance_id}`
- Returns: refreshed `Instance`
- Raises: common API exceptions

### `restart(instance_id: int, *, wait=False, timeout=600) -> Instance`

- Endpoint sequence:
    - `PUT /api/instances/{instance_id}/restart`
    - `GET /api/instances/{instance_id}`
- Returns: refreshed `Instance`
- Raises: common API exceptions

### `suspend(instance_id: int) -> Instance`

- Endpoint sequence:
    - `PUT /api/instances/{instance_id}/suspend`
    - `GET /api/instances/{instance_id}`
- Returns: refreshed `Instance`
- Raises: common API exceptions

### `resize(instance_id: int, plan_id: int) -> Instance`

- Endpoint sequence:
    - `PUT /api/instances/{instance_id}/resize`
    - `GET /api/instances/{instance_id}`
- Parameters:
    - `plan_id`: new service plan ID
- Returns: resized `Instance`
- Raises: common API exceptions

### `wait_for_status(instance_id: int, target_status: str, timeout: int = 300, poll_interval: int = 5) -> Instance`

Client-side polling helper.

- Endpoint sequence:
    - repeated `GET /api/instances/{instance_id}` until target status or timeout
- Parameters:
    - `target_status`: desired status string (`running`, `stopped`, etc.)
    - `timeout`: max wait in seconds
    - `poll_interval`: sleep interval between polls
- Returns: `Instance` once target status matches
- Raises:
    - common API exceptions from internal `get`
    - `TimeoutError` when timeout is exceeded
    - `RuntimeError` if instance enters `failed` state

### `wait_until_running(instance_id: int, timeout: int = 300) -> Instance`

- Endpoint behavior: same as `wait_for_status(..., target_status="running")`
- Returns: `Instance`
- Raises: same as `wait_for_status`

### `wait_until_stopped(instance_id: int, timeout: int = 300) -> Instance`

- Endpoint behavior: same as `wait_for_status(..., target_status="stopped")`
- Returns: `Instance`
- Raises: same as `wait_for_status`

### `get_console(instance_id: int) -> dict[str, Any]`

- Endpoint: `GET /api/instances/{instance_id}/console`
- Returns: raw console payload (`url`, credentials, metadata)
- Raises: common API exceptions

### `get_history(instance_id: int, max_results: int | None = None) -> list[dict[str, Any]]`

- Endpoint: `GET /api/instances/{instance_id}/history`
- Parameters:
    - `max_results`: maps to query `max`
- Returns: list from response key `processes`
- Raises: common API exceptions

---

## Snapshot management

See [snapshot safeguards](recovery.md) for permissions, verification and rollback limits.

### `list_snapshots(instance_id: int) -> list[Snapshot]`

- Endpoint: `GET /api/instances/{instance_id}/snapshots`
- Returns: `list[Snapshot]`
- Raises: common API exceptions

### `create_snapshot(instance_id: int, name: str, *, description=None, timeout=600) -> Snapshot`

- Endpoint: `PUT /api/instances/{instance_id}/snapshot`
- Parameters:
    - `name`: snapshot name
    - `description`: optional description
- Returns: `Snapshot`
- Raises: common API exceptions

### `restore_snapshot(instance_id, snapshot_id, *, snapshot_name, confirm) -> bool`

The [confirmed restore operation](recovery.md) requires an exact name and explicit acknowledgment. The lower-level rollback method remains available.

### `revert_snapshot(instance_id: int, snapshot_id: int, *, expected_name=None) -> bool`

- Endpoint: `PUT /api/instances/{instance_id}/revert-snapshot/{snapshot_id}`
- The instance should be stopped before reverting
- Returns: `True` when revert is initiated
- Raises: common API exceptions

### `delete_snapshot(instance_id: int, snapshot_id: int, *, expected_name=None, timeout=600) -> bool`

- Endpoint: `DELETE /api/snapshots/{snapshot_id}`
- Returns: `True` on success
- Raises: common API exceptions

---

## Provisioning discovery

These helpers resolve the IDs and codes required by `create()` using permission-safe endpoints (the admin-level `clouds`/`plans` endpoints are restricted on most accounts).

### `list_resource_pools(group=None, *, cloud_id=None, group_id=None, provision_type_code="openstack") -> list[ResourcePool]`

- Endpoint: `GET /api/options/zonePools?cloudId={cloud_id}&groupId={group_id}`
- A resource pool is where an instance is hosted; its `code` is the `resource_pool_id` for `create()`
- Parameters:
    - `group`: group name or ID — when given, `cloud_id` and `group_id` are resolved from it automatically (the group embeds its cloud/zone IDs)
    - `cloud_id` / `group_id`: explicit IDs, required if `group` is not given
    - `provision_type_code`: provisioning type, defaults to `"openstack"`
- Returns: `list[ResourcePool]` (group-header rows are filtered out)
- Raises: `ValueError` if neither `group` nor both `cloud_id`/`group_id` are provided, or the group has no associated cloud

### `get_resource_pool(name: str, *, group=None, cloud_id=None, group_id=None, provision_type_code="openstack") -> ResourcePool`

- Fetches a single pool by display name **or** code (e.g. `"pool-214"`)
- Same resolution rules as `list_resource_pools`
- Returns: `ResourcePool`
- Raises: `NotFoundError` if no pool matches `name`

### `list_service_plans(zone_id=None, layout_id=None, group_id=None, *, resource_pool_id=None) -> list[dict[str, Any]]`

- Endpoint: `GET /api/instances/service-plans?zoneId={zone_id}&layoutId={layout_id}&siteId={group_id}&resourcePoolId={pool_code}`
- Returns available service plans (CPU/memory/storage tiers) scoped to the provisioning context
- `zone_id` and `layout_id` are required by the API; use the discovered cloud and `instance_type.default_layout_id`
- `resource_pool_id` accepts a numeric pool ID or its `pool-...` code. MTN OpenStack layouts require it; omitting it can return HTTP 500. `provision()` resolves the selected pool before plan discovery.
- Returns: list of plan dicts from response key `plans`

**`ResourcePool` model fields:** `id` (numeric), `code` (alias of API `value`, e.g. `"pool-214"`), `name`, `external_id` (OpenStack pool ID), `is_default`.

## Explicit VM placement

Pass `network_id` to select a primary network and use the project-aware request builder. The following example performs discovery only.

```python
request = dict(
    name="web-01", group="site", cloud_id=2, resource_pool="dev",
    type="MTN-CS10", plan="G2S4", network_id=4,
    additional_network_ids=[5], data_volumes={"reports": 20},
    security_groups=["web"], install_agent=False,
    shutdown_days=1, expire_days=2,
)
preview = cloud.instances.provision(**request, dry_run=True)
print(preview["zoneId"], preview["volumes"], preview["networkInterfaces"])
```

Remove `dry_run=True` only when you intend to provision a billable VM. Submission repeats discovery. With `network_id` the preview is the resolved wire payload. Without it the original compact dry-run dictionary remains available. Use one VM per request and keep raw `options`, `network_interfaces` and `volumes` for the low-level path.

The primary and secondary networks must be active in the selected group, cloud and project. The root disk uses whole GiB from the plan. The project default security group remains attached. The agent defaults to the primary network's external router connectivity. Set `install_agent` explicitly to bypass detection. `floating_ip_pool` selects a named allocation pool during creation. A requested public address is checked after the VM starts when waiting.

## Edit an existing VM

| Method on `cloud.instances` | Behavior |
| --- | --- |
| `get_service_plan(plan, zone_id=..., layout_id=..., group_id=..., resource_pool_id=...)` | Resolve a project plan by name, code or ID. |
| `change_plan(id, plan)` | Check a running root-only VM and wait for the new plan. The lower-level `resize` submits an explicit plan ID. |
| `update_attachments(id, add_network_ids=[...], add_disks={"logs": 20}, grow_disks={"data": 60})` | Preserve existing attachments. Disk sizes are final whole GiB values. A resize may interrupt service. |
| `set_power(id, "stopped")` | Converge to `running`, `stopped` or `suspended`. Use `restart(id, wait=True)` to check for a fresh restart transition. |
| `observe_agent(id)` | Return reported installation status, source and available version and heartbeat evidence. |
| `security_group_ids(id)`, `set_security_groups(id, ["web"])` | Inspect or replace effective membership while retaining the default group. |
| `list_floating_ips(project_id=...)` | Show addresses assigned to visible VMs. |
| `set_floating_ip(id, pool="public")` | Allocate and confirm an address. Pass `pool=None, expected_ip=...` to detach a known address. It may remain allocated. |
| `wait_until_deleted(id)` | Resume observation after deletion without resubmitting a request. |

## Weekly power schedules

```python
from mtn_cloud.models import PowerScheduleSettings

settings = PowerScheduleSettings(
    name="office-hours", timezone="Africa/Lagos",
    hours={"monday": "08:30-17:00", "sunday": "00:00-00:00"},
)
schedule = cloud.power_schedules.create(settings)
```

Schedules start disabled. Omitted days run all day. `00:00-00:00` keeps a VM off for the day. `update(schedule.id, settings)` replaces all days. Set `stop_only=True` to schedule only shutdowns. Inspect with `get(id)` and remove a schedule with `delete(id)`.

Read `assignment(instance_id)` before changing a VM. Use `assign(instance_id, schedule.id)` when unassigned. Supply `expected=old_id` for a replacement or `assign(instance_id, None, expected=old_id)` for removal.
