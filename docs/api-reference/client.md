# Client: `MTNCloud`

### `MTNCloud(token=None, username=None, password=None, url=None, timeout=None, verify_ssl=None, config=None, *, token_file=None)`

Creates an SDK client and lazy-loads resource managers.

- Endpoint: None (constructor does not make API calls)
- Parameters:
    - `token`: API bearer token
    - `token_file`: path to one rotating bearer token
    - `username`, `password`: OAuth password-grant alternative
    - `url`: MTN Cloud base console URL, no `/api` needed
    - `timeout`: request timeout in seconds
    - `verify_ssl`: enable/disable TLS certificate validation; when omitted,
      `MTN_CLOUD_VERIFY_SSL` or the configuration default is used
    - `config`: explicit `MTNCloudConfig` object (overrides other args)
- Returns: `MTNCloud`
- Raises:
    - `pydantic.ValidationError` if config values violate `MTNCloudConfig` constraints

Tokens and passwords are stored as masked secret values. Use
`config.get_token_value()` or `config.get_password_value()` only when an explicit
integration needs the underlying value; normal SDK usage never needs to reveal
them.

`cloud.routers` exposes router discovery, MTN router creation/deletion, and explicit
readiness/deletion waits. See the [Routers API](./routers.md).

See [tenant and placement controls](placements.md) for `expected_tenant_id`,
`allowed_principal_ids`, `placement_policy` and `require_verified_catalog_price`.
Use the [manager index](index.md#additional-managers) to locate service-specific operations.

The HTTP client handles authentication and request failures as follows.


- preserves the `mtn-cloud-python/<version>` user-agent identity required by the
  MTN API edge
- recursively redacts secrets from debug logs and raised error response payloads
- retries 429 and transient 5xx responses only for `GET`, `HEAD`, and `OPTIONS`
- does not automatically status-retry `POST`, `PUT`, `PATCH`, or `DELETE` calls
- handles both delta-seconds and HTTP-date `Retry-After` headers.

### `whoami() -> User`

- Endpoint: `GET /api/whoami`
- Parameters: none
- Returns: `User`
- Raises: common API exceptions

### `ping() -> bool`

Connectivity/auth convenience check.

- Endpoint sequence:
    - `GET /api/whoami` (via `whoami()`)
- Parameters: none
- Returns:
    - `True` if request succeeds
    - `False` for any exception
- Raises: none (exceptions are swallowed and converted to `False`)

### `close() -> None`

- Endpoint: None
- Parameters: none
- Returns: `None`
- Raises: none

## Shared defaults and rotating tokens

```python
from pathlib import Path
from mtn_cloud import MTNCloud, MTNCloudConfig

config = MTNCloudConfig(
    token_file=Path.home() / ".config" / "mtn" / "token",
    group="operations",
    cloud_id=4,
    project="reporting",
    default_labels=("reporting", "production"),
    default_tags={"team": "platform"},
)
with MTNCloud(config=config) as cloud:
    project = cloud.projects.get()
    for vm in cloud.instances.discover(name_regex="^worker-"):
        print(project.name, vm.id, vm.network_ids)
```

You can also use `MTNCloud(token_file=path)` or set `MTN_CLOUD_TOKEN_FILE`. Use one regular file containing a single bearer token of at most 64 KiB. Keep it private and outside version control. Remove any `MTN_CLOUD_TOKEN`, `MTN_CLOUD_USERNAME` and `MTN_CLOUD_PASSWORD` values from the environment or `.env` before selecting a file.

The SDK requires verified HTTPS, reads the file on first use and caches the token. On HTTP 401 a GET can retry once if the file changed. Configured tenant and principal checks run again before the retry. A rejected write raises `AuthenticationError` and clears that credential. Check the operation outcome before retrying. The next request reads the file again.

Use `project` or `resource_pool` as the default project selector. Explicit arguments override the matching defaults. `group`, `cloud_id` and `availability_zone` also accept the corresponding `MTN_CLOUD_` settings. Encode `MTN_CLOUD_DEFAULT_LABELS` as a JSON array and `MTN_CLOUD_DEFAULT_TAGS` as a JSON object. The SDK preserves the first occurrence of each label and gives resource tags precedence by key. Inspect the result with `config.effective_labels(labels)` and `config.effective_tags(tags)`.

Defaults apply to placement-aware methods. Use `iter_all()` for an unscoped inventory and `iter_all(exact_name="reports")` for a case-sensitive filter across pages. The matching field is the username for users and the authority for roles. Defaults do not restrict access. Use [placement policies](placements.md) for enforcement.
