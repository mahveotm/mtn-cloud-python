# API Reference

This section documents the public SDK surface in endpoint-first format.

## Sections

- [Client (`MTNCloud`)](./client.md)
- [Instances (`cloud.instances`)](./instances.md)
- [Instance Types (`cloud.instance_types`)](./instance-types.md)
- [Networks (`cloud.networks`)](./networks.md)
- [Routers (`cloud.routers`)](./routers.md)
- [Clouds (`cloud.clouds`)](./clouds.md)
- [Groups (`cloud.groups`)](./groups.md)
- [Projects (`cloud.projects`)](./projects.md)
- [Plans (`cloud.plans`)](./plans.md)
- [Storage Buckets (`cloud.storage_buckets`)](./storage-buckets.md)
- [Archive Buckets (`cloud.archive_buckets`)](./archive-buckets.md)
- [Security Groups (`cloud.security_groups`)](./security-groups.md)
- [Backups (`cloud.backups`)](./backups.md)
- [Virtual Images (`cloud.virtual_images`)](./virtual-images.md)

## Additional managers

| Guide | Client attributes |
| --- | --- |
| [VM power schedules](instances.md#weekly-power-schedules) | `power_schedules` |
| [IP pools, domains and peering](network-services.md) | `ip_pools`, `network_domains`, `network_peerings` |
| [Load balancers and TLS](load-balancers.md) | `load_balancers`, `ssl_certificates` |
| [Catalog and Kubernetes](catalog.md) | `catalog`, `catalog_orders`, `apps`, `kubernetes` |
| [Block storage](volumes.md) | `storage_servers`, `datastores`, `volume_types`, `volumes` |
| [MTN Object Storage](mos.md) | `mos` |
| [Recovery readiness](recovery.md) | `recovery` |
| [Automation](automation.md) | `tasks`, `workflows`, `execute_schedules`, `jobs` |
| [Monitoring](monitoring.md) | `monitoring_checks`, `monitoring_groups`, `monitoring_alerts`, `contacts` |
| [Identity and secrets](identity.md) | `users`, `user_groups`, `roles`, `key_pairs`, `credentials`, `cypher` |
| [Administration](administration.md) | `budgets`, `environments`, `scale_thresholds`, `wiki_pages` |
| [Tenant and placement controls](placements.md) | `placements` |
| [Access and activity reviews](audits.md) | `audits` |
| [VM exposure](exposure.md) | `exposure` |

## Conventions

Name and code lookups check for a unique, case-sensitive match across result
pages. Missing matches raise `NotFoundError` and duplicates raise `ValueError`.


- Base URL: `https://console.cloud.mtn.ng` by default (configurable via `MTN_CLOUD_URL`).
- API prefix: the SDK automatically appends `/api`.
- Endpoint examples below are shown as relative API paths, e.g. `GET /api/instances`.
- All resource managers are accessed from a client instance:

```python
from mtn_cloud import MTNCloud

cloud = MTNCloud(token="...")
```

## Common Exceptions

All HTTP-backed methods may raise these exceptions based on API response or transport errors:

| Exception | When it is raised |
|---|---|
| `AuthenticationError` | `401` or missing/invalid credentials |
| `ForbiddenError` | `403` insufficient permission |
| `NotFoundError` | `404` resource not found |
| `ValidationError` | `400` invalid input/payload; carries `.errors` |
| `QuotaExceededError` | `402` quota or limit exceeded; carries `.quota_type`, `.current`, `.limit` |
| `ResourceConflictError` | `409` resource conflict or invalid state transition |
| `RateLimitError` | `429` too many requests; carries `.retry_after` |
| `ServerError` | `5xx` backend failure |
| `TimeoutError` | request timeout; carries `.timeout` |
| `MTNCloudError` | connection errors, unknown status codes, generic request failures |

Method-specific local exceptions (for example `FileNotFoundError`) are documented per method.

## Shared `list(...)` Query Arguments

Most resource managers implement a `list(...)` variant with these common query controls:

| Argument | API Query Key | Notes |
|---|---|---|
| `max_results` | `max` | Maximum returned rows |
| `offset` | `offset` | Pagination offset |
| `sort` | `sort` | Sort field |
| `direction` | `direction` | `asc` or `desc` |
| `phrase` | `phrase` | API-side search phrase |
| `**filters` | passthrough | Extra endpoint-specific filters |

## Shared Inherited Helpers

Managers derived from `BaseResource`, including instances, networks and plans, share the following helpers.

### `resource.exists(resource_id: int) -> bool`

- Endpoint sequence:
    - `GET /api/<resource-path>/{resource_id}`
- Returns:
    - `True` if found
    - `False` only when `NotFoundError` occurs
- Raises:
    - Any non-`NotFoundError` common API exception

### `resource.paginate(page_size=100, start_offset=0, sort=None, direction=None, phrase=None, **filters) -> Iterator[list[Model]]`

- Behavior:
    - Repeatedly calls `list(...)` with `max_results=page_size`
    - Increments pagination offset until a partial page or empty page is returned
- Parameters:
    - `page_size`: number of items per page (must be `>= 1`)
    - `start_offset`: initial pagination offset (must be `>= 0`)
    - `sort`, `direction`, `phrase`, `**filters`: same semantics as `list(...)`
- Yields:
    - `list[Model]` per page
- Raises:
    - `ValueError` for invalid pagination arguments
    - common API exceptions from internal `list(...)` calls

### `resource.iter_all(page_size=100, start_offset=0, sort=None, direction=None, phrase=None, *, name_regex=None, **filters) -> Iterator[Model]`

- Behavior:
    - Flattens items from `paginate(...)`
    - `name_regex` applies a Python regular expression to each name locally, across all pages
- Parameters:
    - Same as `paginate(...)`
- Yields:
    - Individual resource model instances
- Raises:
    - Same as `paginate(...)`


## References

- MTN Cloud Console: <https://console.cloud.mtn.ng>
- MTN Cloud Guide: <https://cloud.mtn.ng/documentation>
- Morpheus API Documentation (supplementary): <https://apidocs.morpheusdata.com/>
- SDK Source: <https://github.com/mahveotm/mtn-cloud-python>
