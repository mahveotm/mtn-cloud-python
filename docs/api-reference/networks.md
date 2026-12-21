# Resource: `cloud.networks` (`NetworksResource`)

### `list(max_results=None, offset=0, sort=None, direction=None, phrase=None, name=None, cloud_id=None, **filters) -> list[Network]`

- Endpoint: `GET /api/networks`
- Parameters:
    - Shared list args
    - `name`: network name filter
    - `cloud_id`: mapped to query `zoneId`
- Returns: `list[Network]`
- Raises: common API exceptions

### `discover(*, group=None, resource_pool=None, cloud_id=None, name_regex=None) -> list[Network]`

Read all pages using the client defaults for omitted selectors. A project name
or code requires a group. Specify `cloud_id` if the group has several clouds.
The result is sorted by name and ID. Use `iter_all()` for tenant-wide discovery.

### `get(network_id: int, *, timeout=None) -> Network`

- Endpoint: `GET /api/networks/{network_id}`
- Returns: `Network`
- Raises: common API exceptions

### `get_by_name(name: str, cloud_id: int | None = None, *, project_id: int | None = None, include_details=False) -> Network`

- Endpoint sequence:
    - `GET /api/networks?name=<name>&max=100`, paging to check for duplicate exact names
    - Uses `zoneId=<cloud_id>` for an explicit or configured cloud
    - Checks `zonePool.id` when `project_id` is provided
    - Use `include_details=True` to verify the selected name and scope against
      the detail response and populate `network.subnet_ids` for routers.
- Returns: `Network`
- Raises:
    - common API exceptions
    - `NotFoundError` when no exact match
    - `ValueError` when multiple exact names match in the selected cloud; use a unique name or `get(id)`

### `list_by_cloud(cloud_id: int) -> list[Network]`

- Endpoint: `GET /api/networks?zoneId=<cloud_id>`
- Returns: `list[Network]`
- Raises: common API exceptions

### `provision(name, *, group=None, resource_pool=None, cloud_id=None, type=None, timeout=600, ...)`

Resolve the group, cloud and project using explicit arguments or client defaults.
Use a network type name or code from `list_types()`. An OpenStack network
needs a project. With a CIDR, `openstackPrivate` creation waits for MTN to
publish a subnet ID, even if the network is already active.

```python
network = cloud.networks.provision(
    "app", group="engineering", resource_pool="dev",
    type="openstackPrivate", cidr="10.8.0.0/24", dhcp_server=True,
)
print(network.id, network.subnet_ids)
```

The polling timeout is in seconds. If confirmation fails after allocation,
inspect `error.response["network_id"]` before retrying. For a direct request
with numeric IDs, use `create()` below.

### `create(name: str, *, cloud_id: int, group_id: int, type_id=None, resource_pool_id=None, display_name=None, labels=None, description=None, cidr=None, gateway=None, dns_primary=None, dns_secondary=None, vlan_id=None, switch_id=None, pool_id=None, allow_static_override=None, assign_public_ip=None, active=None, dhcp_server=None, network_domain_id=None, search_domains=None, network_proxy_id=None, appliance_url_proxy_bypass=None, no_proxy=None, visibility=None, tenant_ids=None, resource_permission_all=None, resource_permission_site_ids=None) -> Network`

- Endpoint: `POST /api/networks`
- Parameters:
    - Required:
        - `name`: network name
        - `cloud_id`: cloud/zone ID
        - `group_id`: group/site ID
    - Required for OpenStack networks (e.g. `openstackPrivate`):
        - `type_id`: an OpenStack network type ID from `list_types(openstack_only=True)`
        - `resource_pool_id`: numeric resource pool ID (sent as `zonePool`); get it from `instances.get_resource_pool(...).id`
    - Common optional network config:
        - `display_name`, `labels`, `description`, `cidr`, `gateway`
        - `dns_primary`, `dns_secondary`, `vlan_id`, `switch_id`, `pool_id`
        - `allow_static_override`, `assign_public_ip`, `active`, `dhcp_server`
        - `network_domain_id`, `search_domains`, `network_proxy_id`
        - `appliance_url_proxy_bypass`, `no_proxy`, `visibility`
        - `tenant_ids`, `resource_permission_all`, `resource_permission_site_ids`
- Returns: `Network`
- Raises: common API exceptions

Creation merges client `default_labels` with the supplied labels. Read
`network.effective_labels` for the observed labels excluding the reserved
`pcx-group:` membership markers.

### `update(network_id: int, *, name=None, timeout=None, display_name=None, labels=None, description=None, cidr=None, gateway=None, dns_primary=None, dns_secondary=None, vlan_id=None, switch_id=None, pool_id=None, allow_static_override=None, assign_public_ip=None, active=None, dhcp_server=None, network_domain_id=None, search_domains=None, network_proxy_id=None, appliance_url_proxy_bypass=None, no_proxy=None, visibility=None, tenant_ids=None, resource_permission_all=None, resource_permission_site_ids=None) -> Network`

- Endpoint: `PUT /api/networks/{network_id}`
- Parameters:
    - `network_id`: target network ID
    - Optional fields mirror `create(...)` (except required create-only identifiers)
- Returns: `Network`
- Raises: common API exceptions

Omit `labels` to leave all labels unchanged. To replace application labels,
pass a list. This preserves peering membership and merges configured defaults.
An explicit `timeout` on `get()` or `update()` sets the HTTP timeout in seconds.

### `delete(network_id: int, *, wait=False, timeout=600) -> bool`

Use `wait=True` to confirm removal. If removal has started, the SDK waits for
a detail read to return 404. Resume polling with `wait_until_deleted(network_id)`.
Both methods accept a polling timeout in seconds.


- Endpoint: `DELETE /api/networks/{network_id}`
- Returns: `True`
- Raises: common API exceptions

### `list_subnets(network_id: int) -> list[Subnet]`

Read the specified network's subnets and reject unrelated rows.

### `list_all_subnets(*, network_id=None, project_id=None, resource_pool=None, use_default_project=False, name=None) -> list[Subnet]`

The default inventory spans the tenant. Choose one project filter if needed.
Use `project_id` for a numeric ID, `resource_pool` for a name or code in the
configured group and cloud, or `use_default_project=True` for the configured
project.

Omit the network ID to read all pages of `/api/subnets`. A project filter
requires a parent network in that project. A name filter matches exactly.
Use `get_subnet(id, network_id=...)` or `get_subnet_by_name(name, network_id=...)`
to select one subnet. For newly provisioned networks use
`wait_for_subnet(network_id, cidr=None, timeout=300, poll_interval=2)`.
Choose a CIDR if the network has multiple subnets. Times are in seconds.
See also [IP pools, domains and peering](network-services.md).

- Endpoint: `GET /api/networks/{network_id}/subnets`
- Returns: `list[Subnet]`
- Raises: common API exceptions; `MTNCloudError` if a returned subnet does not identify the requested parent network. Retry discovery after network provisioning completes.

### `list_types(name=None, code=None, phrase=None, openstack_only=False) -> list[NetworkTypeInfo]`

- Endpoint: `GET /api/network-types`
- Parameters:
    - `name`: exact name filter
    - `code`: exact code filter
    - `phrase`: phrase filter
    - `openstack_only`: client-side filter on returned `is_openstack`
- Returns: `list[NetworkTypeInfo]`
- Raises: common API exceptions

### `get_type(type_id: int) -> NetworkTypeInfo`

- Endpoint: `GET /api/network-types/{type_id}`
- Returns: `NetworkTypeInfo`
- Raises: common API exceptions

### `list_pools(max_results=None, offset=0, phrase=None) -> list[NetworkPool]`

- Endpoint: `GET /api/networks/pools`
- Parameters:
    - `max_results`: maps to query `max`
    - `offset`: pagination offset
    - `phrase`: search phrase
- Returns: `list[NetworkPool]` (each includes its `ip_ranges`, `ip_count`, `free_count`)
- Raises: common API exceptions

### `get_pool(pool_id: int) -> NetworkPool`

- Endpoint: `GET /api/networks/pools/{pool_id}`
- Returns: `NetworkPool`
- Raises: common API exceptions

### `list_pool_ips(pool_id: int, *, max_results=None, phrase=None, ip_address=None, hostname=None) -> list[NetworkPoolIp]`

- Endpoint: `GET /api/networks/pools/{pool_id}/ips`
- Parameters:
    - `max_results`: maps to query `max`
    - `phrase`: partial match on `ipAddress` or `hostname`
    - `ip_address`: exact IP match
    - `hostname`: exact hostname match
- Returns: `list[NetworkPoolIp]`
- Raises: common API exceptions

> **Note:** Standalone floating-IP endpoints (`/api/networks/floating-ips`) are restricted (HTTP 403) on MTN Cloud tenant accounts and are not exposed by the SDK. Use an [MTN router](./routers.md) for a network gateway, or the instance's `os_external_network_id` for public connectivity during provisioning.


For router public gateways, use `cloud.routers.list_external_networks()` or
`get_external_network()`; these options may not appear in ordinary network lookups.
