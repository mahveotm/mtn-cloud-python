# Routers: `cloud.routers`

Access via `cloud.routers`. List and get inspect router records. Creation and
deletion support only MTN's `neutronRouter` type; the type is resolved automatically.

### `discover(*, group=None, resource_pool=None, cloud_id=None, name_regex=None) -> list[Router]`

Read all pages using explicit scope or configured defaults. A scoped search
requires at least one internal network in scope. A shared public gateway
alone cannot establish router membership. Results are sorted by name and ID.

### `get_by_name(name: str) -> Router`

Returns a unique exact router name match across pages of `GET /api/networks/routers`.

### `list_external_networks(*, group=..., resource_pool=..., cloud_id=None) -> list[ExternalNetwork]`

Omitted group, project and cloud arguments use the client defaults for
both gateway methods. Empty names are invalid.

- Endpoint: `GET /api/options/openstackExternalNetworks`, after group, pool, and
  MTN router-type resolution.
- Parameters:
    - `group`: group name or numeric ID.
    - `resource_pool`: project name, code, or numeric ID, scoped to the selected group and cloud.
    - `cloud_id`: optional cloud ID; inferred only if the group has exactly one cloud.
- Returns: gateway options with `name` and numeric Morpheus `id`. These IDs may
  not be readable through the ordinary networks endpoint. An empty list means
  no gateways are available in the selected scope.
- Raises: `NotFoundError` for a missing group/pool, `ValueError` for ambiguous or
  invalid scope, and common API exceptions.

### `get_external_network(name: str, *, group=..., resource_pool=..., cloud_id=None) -> ExternalNetwork`

- Uses the same scoped discovery as `list_external_networks()`.
- Returns: one exact-name match, with an `id` suitable for `create(external_network_id=...)`.
- Raises: `NotFoundError` with available names if no match exists, `ValueError`
  if the name is empty or ambiguous, and the same scope/API errors as listing.

### `list(max_results=None, offset=0, sort=None, direction=None, phrase=None, **filters) -> list[Router]`

- Endpoint: `GET /api/networks/routers`
- Parameters: shared list query arguments; see [API conventions](./index.md).
- Returns: router records visible to the account, including their type and status.
- Raises: common API exceptions.

### `get(resource_id: int) -> Router`

- Endpoint: `GET /api/networks/routers/{id}`
- Parameters: numeric Morpheus router ID.
- Returns: `Router`, including `status`, `type`, `site`, `zone`, `interfaces`,
  `external_network`, `external_ip`, and `external_id` when available.
- Raises: `NotFoundError` when absent; common API exceptions.

### `provision(name, *, internal_subnet_ids, group=None, resource_pool=None, cloud_id=None, external_network_id=None, enabled=True, timeout=300)`

Resolve a project by name, code or ID and wait for a ready router. Supply
the same scope as the internal subnets. With client defaults configured,
you can use the network returned from [network provisioning](networks.md).

```python
router = cloud.routers.provision("app-router", internal_subnet_ids=network.subnet_ids)
print(router.id, router.status)
```

A public gateway is optional. Use `external_network_id=gateway.id` with
the result from `get_external_network()` to request one. The timeout is
in seconds. After an accepted request, inspect `error.response["router_id"]`
on a polling error.

### `create(name: str, *, group_id: int, cloud_id: int, resource_pool_id: int, internal_subnet_ids: list[int], external_network_id: int | None = None, enabled: bool = True) -> Router`

- Endpoint: `POST /api/networks/routers`, followed by a router read.
- Parameters:
    - `name`: nonempty router name.
    - `group_id`, `cloud_id`: group and its selected cloud.
    - `resource_pool_id`: numeric project ID from `instances.get_resource_pool(...).id`.
    - `internal_subnet_ids`: nonempty list of positive Morpheus subnet IDs from
      `networks.list_subnets(...)`. Subnets must belong to the selected project.
    - `external_network_id`: optional public network ID from `routers.get_external_network(...).id`.
    - `enabled`: whether the router is enabled; defaults to `True`.
- Returns: initial `Router` record. Provisioning may still be in progress.
- Raises: Pydantic `ValidationError` for invalid inputs; `ValueError` when the MTN
  router type is unavailable; common API exceptions. A failed read after successful
  submission raises `MTNCloudError` with `response["router_id"]` for cleanup.

Call `wait_until_ready(router.id)` to confirm backend readiness.

### `update(router_id, *, internal_subnet_ids=None, external_network_id=None, detach_gateway=False, enabled=None, timeout=300, poll_interval=5) -> Router`

Specify the complete desired list of internal subnet IDs when changing
attachments. Omitted settings are preserved. To detach the gateway, use
`detach_gateway=True`. The SDK verifies enablement, gateway and actual subnet
membership after submitting the change. Use `router.internal_network_ids`
to inspect the attached networks without the external gateway.

### `delete(router_id: int) -> bool`

- Endpoints: reads the router to check its type, then `DELETE /api/networks/routers/{id}`.
- Returns: `True` when deletion is submitted or the router is already absent.
- Raises: `ValueError` for a non-MTN router; common API exceptions.

Remove the router from [peering groups](network-services.md#network-peering) first.
Call `wait_until_deleted(router_id)` to confirm removal. Existing networks and
resource pools are not deleted.

### `wait_until_ready(router_id: int, timeout: float = 300, poll_interval: float = 5) -> Router`

- Endpoint: polls `GET /api/networks/routers/{id}`.
- Parameters: router ID and positive timeout/poll interval in seconds.
- Returns: router with status `ok`, `available`, or `active`.
- Raises: `MTNCloudError` for `failed`/`error` status, SDK `TimeoutError` on timeout,
  `ValueError` for invalid timing or a non-MTN router, and common API exceptions.
  Provisioning failure and polling timeout errors include `response["router_id"]`.

### `wait_until_deleted(router_id: int, timeout: float = 300, poll_interval: float = 5) -> bool`

- Endpoint: polls `GET /api/networks/routers/{id}` until it returns 404.
- Returns: `True` after removal.
- Raises: SDK `TimeoutError` with `response["router_id"]`, `ValueError` for invalid
  timing, and common API exceptions. Authorization and server errors are not
  treated as successful deletion.

See the [Networking guide](../networking.md#create-an-mtn-router) for a complete example.
