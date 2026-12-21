# Resource: `cloud.plans` (`PlansResource`)

### `list(max_results=None, offset=0, sort=None, direction=None, phrase=None, name=None, **filters) -> list[ServicePlan]`

- Endpoint: `GET /api/service-plans`
- Parameters:
    - Shared list args
    - `name`: plan name filter
- Returns: `list[ServicePlan]`
- Raises: common API exceptions

### `get(plan_id: int) -> ServicePlan`

- Endpoint: `GET /api/service-plans/{plan_id}`
- Returns: `ServicePlan`
- Raises: common API exceptions

### `get_by_name(name: str) -> ServicePlan`

- Endpoint sequence:
    - `GET /api/service-plans?name=<name>` (paginated)
- Returns: `ServicePlan`
- Raises:
    - common API exceptions
    - `NotFoundError` when no match

### `find(cores=None, memory_gb=None, storage_gb=None) -> ServicePlan | None`

Client-side selector for first plan meeting minimum requirements.

- Endpoint sequence:
    - `GET /api/service-plans`
- Parameters:
    - `cores`: minimum CPU cores
    - `memory_gb`: minimum memory in GB
    - `storage_gb`: minimum storage in GB
- Returns:
    - `ServicePlan` first match
    - `None` if no plan satisfies constraints
- Raises: common API exceptions

## Tenant-scoped service plans

Use `discover` to query `GET /api/instances/service-plans` with the resolved site, cloud, layout and project. This is useful when the global plan inventory requires administrative access.

```python
scope = dict(type="MTN-CS10", group="operations", resource_pool="reporting")
plans = cloud.plans.discover(**scope, name_regex="^G")
for plan in plans:
    print(plan.name, plan.cores, plan.memory_gb, plan.storage_gb)
selected = cloud.plans.resolve("G2S4", **scope)
```

Both methods use client defaults for omitted placement inputs. Select `cloud_id` for a multi-cloud group. `resolve` checks a plan ID, code or exact name and rejects ambiguous matches. `max_cpu` reads the provisioning response's `maxCpu`. The `cores` property also supports `maxCores` from the global inventory.
