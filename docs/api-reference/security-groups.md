# Resource: `cloud.security_groups` (`SecurityGroupsResource`)

### `list(max_results=None, offset=0, phrase=None, name=None, **filters) -> list[SecurityGroup]`

- Endpoint: `GET /api/security-groups`
- Parameters:
    - Shared list args (see [API Reference](./index.md#shared-list-query-arguments))
    - `name`: filter by name
- Returns: `list[SecurityGroup]` — each includes its embedded `rules` list
- Raises: common API exceptions

### `discover(*, name=None, resource_pool_id=None, resource_pool=None, use_default_project=False)`

List all visible groups sorted by ID, optionally matching an exact name.
Choose at most one project filter. Use `resource_pool_id` for a numeric ID,
`resource_pool` for a name or code in the configured group and cloud, or
`use_default_project=True` for the configured project. The returned
`external_id` and `status` are populated only for a single matching location.

### `get(security_group_id: int) -> SecurityGroup`

- Endpoint: `GET /api/security-groups/{security_group_id}`
- Returns: `SecurityGroup` with all rules populated
- Raises: common API exceptions

### `get_by_name(name: str, *, resource_pool_id=None) -> SecurityGroup`

- Endpoint sequence:
    - `GET /api/security-groups?name=<name>` (paginated)
- Parameters:
    - `name`: security group name
- Returns: `SecurityGroup`
- Raises:
    - common API exceptions
    - `NotFoundError` when no group matches

### `create(name: str, *, description=None, active=None, cloud_id=None, resource_pool_id=None) -> SecurityGroup`

- Endpoint: `POST /api/security-groups`
- Parameters:
    - `name`: group name
    - `description`: optional description
- Returns: created `SecurityGroup`
- Raises: common API exceptions

### `update(security_group_id: int, *, name=None, description=None, active=None) -> SecurityGroup`

- Endpoint: `PUT /api/security-groups/{security_group_id}`
- Parameters:
    - `name`: replacement name
    - `description`: replacement description
- Returns: updated `SecurityGroup`
- Raises: common API exceptions

### `delete(security_group_id: int) -> bool`

- Endpoint: `DELETE /api/security-groups/{security_group_id}`
- Returns: `True` on success
- Raises: common API exceptions

---

## Scoped provisioning and effective cloud rules

Pass both `cloud_id` and `resource_pool_id` to place a new group. When
both are omitted and a group and project are configured, creation uses
that scope and waits up to 30 seconds for an available cloud location.
Inspect `error.response["security_group_id"]` after a confirmation failure.
For a full group read, `verified_external_id` exposes its UUID only when
one available location matches the group.

Creation defaults to `active=True`. Updates preserve the observed activation
unless explicitly changed. If MTN omits the current value, supply `active`.

`resolve_ids(groups, cloud_id=..., resource_pool_id=..., include_default=True)`
resolves exact names and numeric IDs in a project's provisioning options,
including the required default group.

Use the Security Groups catalog workflow to verify a cloud rule. The rule's
`remote` is a canonical CIDR or a uniquely identifiable project security group UUID.
Choose a narrow source prefix for ingress.

```python
groups = cloud.security_groups
groups.wait_for_location(sg.id, resource_pool_id=project.id)
rule = groups.create_cloud_rule(
    sg.id, name="web", protocol="tcp", destination_port_range="443",
    remote="192.0.2.14/32",
)
print(rule.id, rule.external_id)
```

Save the returned `CloudRule` receipt. `refresh_cloud_rule(rule)` reads native
group inventory and resolves a confirmed short ID to a UUID. It raises on
conflicting settings and retains the receipt when synchronization is incomplete.
`get_cloud_rule(sg.id, rule.id)`
submits a list workflow. `delete_cloud_rule(rule)` checks the marker,
short cloud ID and exact settings before removal. To change a rule, explicitly
create and verify its replacement and remove the old rule. Consider the
overlap in access while both rules exist.

The workflow supports TCP, UDP and ICMP. Omit ports for ICMP. Use
`direction="egress"` for a destination prefix. It accepts only allow rules
with unrestricted source ports. Native API records can lag behind the cloud.

## Native console rule management

Use `create_rule(..., enabled=False)` for a disabled console record.
The following lower-level methods manipulate MTN console records. A successful
response alone cannot verify that the rule has reached the cloud network.

### `list_rules(security_group_id: int) -> list[SecurityGroupRule]`

- Endpoint sequence:
    - `GET /api/security-groups/{security_group_id}` (rules embedded in response)
- Returns: `list[SecurityGroupRule]`
- Raises: common API exceptions

### `create_rule(security_group_id: int, *, name=None, direction="ingress", policy="accept", protocol=None, port_range=None, destination_port_range=None, source_type="all", source=None, destination_type="instance", destination=None, ethertype=None, priority=None, enabled=None) -> SecurityGroupRule`

- Endpoint: `POST /api/security-groups/{security_group_id}/rules`
- Parameters:
    - `direction`: `"ingress"` or `"egress"`
    - `policy`: `"accept"` or `"deny"`
    - `protocol`: `"tcp"`, `"udp"`, `"icmp"`, or `"any"`
    - `port_range`: source port or range. With a TCP or UDP destination the default is `"1-65535"`
    - `destination_port_range`: destination port or range
    - `source_type`: `"cidr"`, `"group"`, `"instance"`, or `"all"`
    - `source`: CIDR string (required when `source_type="cidr"`)
    - `destination_type`: `"cidr"`, `"group"`, `"instance"`, or `"all"`
    - `destination`: destination CIDR or reference
    - `ethertype`: `"IPv4"` or `"IPv6"`
    - `priority`: integer — lower value = higher priority
    - `enabled`: whether rule is active
- Returns: `SecurityGroupRule`
- Raises: common API exceptions

### `update_rule(security_group_id: int, rule_id: int, *, name=None, direction=None, policy=None, protocol=None, port_range=None, destination_port_range=None, source_type=None, source=None, destination_type=None, destination=None, ethertype=None, priority=None, enabled=None) -> SecurityGroupRule`

This method is deprecated because MTN may reject in-place edits.

- Endpoint: `PUT /api/security-groups/{security_group_id}/rules/{rule_id}`
- Parameters: same as `create_rule`, all optional
- Returns: updated `SecurityGroupRule`
- Raises: common API exceptions

### `delete_rule(security_group_id: int, rule_id: int) -> bool`

- Endpoint: `DELETE /api/security-groups/{security_group_id}/rules/{rule_id}`
- Returns: `True` on success
- Raises: common API exceptions
