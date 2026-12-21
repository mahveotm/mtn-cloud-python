# Users, access and credentials

`cloud.users`, `cloud.user_groups`, `cloud.roles`, `cloud.key_pairs` and
`cloud.credentials` support `list()`, `iter_all()`, `get(id)`, `get_by_name(name)`,
`create()` and `delete(id)`. All except key pairs support `update(id, ...)`.
Deletion reports acceptance. User lookup matches the login, and role lookup
matches the authority. Multiple exact matches raise `ValueError`.
For all matches use `users.iter_all(exact_name="operator")` or
`key_pairs.iter_all(exact_name="deploy")`. The filter is case-sensitive
and applies across pages.

## Inspect access

```python
user = cloud.users.get_by_name("operator")
detail = cloud.users.get(user.id, include_access=True)
print(detail.role_ids)
if detail.access and detail.access.features:
    for grant in detail.access.features:
        print(grant.code, grant.access)
```

- `users.create(username, email=..., role_ids=[...], password=...)` creates an
  account. Optional fields include `first_name`, `last_name`, `password_expired`,
  `receive_notifications`, `linux_key_pair_id` and Linux or Windows usernames
  and passwords (`linux_username`, `linux_password`, `windows_username`,
  `windows_password`).
- `roles.create(name, role_type="user", permission_set=...)` accepts MTN
  permission keys such as `featurePermissions`. Verify the effective grants
  on the user. Account roles and multitenant changes need additional access.
- `user_groups.create(name, user_ids=[...], sudo_access=False)` manages user
  membership and optionally a Linux `server_group`. Cloud placement groups
  use `cloud.groups`.
- On update, supplying `role_ids` or `user_ids` replaces that entire
  membership. An empty list removes all members or assignments.

## Store and rotate secrets

Secret transfers require verified HTTPS. Use relative keys under Cypher's
`secret/` mount. `cypher.create(key, value=..., ttl=3600)` writes a string
and can overwrite the same path. The lease is in seconds. Zero means no
expiry. The API may retain the original lease on replacement.

```python
entry = cloud.cypher.get("reports/db-password")
credential = cloud.credentials.create(
    "reports-login",
    credential_type="username-password",
    username="reports",
    password=entry.value,
)
print(credential.id)
```

Only `cypher.get(key)` explicitly decrypts a value. Its `value` is a
`SecretStr` excluded from model output. Pass it directly to a credential
write. Avoid logging or persisting plaintext. Use
`cypher.inventory.iter_all()` for metadata and `cypher.delete(key)` to
remove an entry. For a single operation, pass
`password=cloud.cypher.get("reports/db-password").value`. The SDK
does not cache the decrypted value. Keep the key name free of secrets.

| Credential type | Required inputs |
| --- | --- |
| `access-key-secret` | `access_key`, `secret_key` |
| `api-key` | `api_key` |
| `client-id-secret` | `client_id`, `client_secret` |
| `email-private-key` | `email`, `key_pair_id` |
| `tenant-username-keypair` | `tenant`, `username`, `key_pair_id` |
| `username-password` | `username`, `password` |
| `username-api-key` | `username`, `api_key` |
| `username-keypair` | `username`, `key_pair_id` |
| `username-password-keypair` | `username`, `password`, `key_pair_id` |

`credentials.update(id, ...)` reads the current credential type. Supply
all required inputs again, including when changing `enabled` or `description`.
MTN does not guarantee preservation of omitted secrets.

`key_pairs.create(name, public_key=...)` accepts an optional `private_key`
and `passphrase`. Rotate by creating another pair and updating dependents
before deleting the old pair. Private keys and passwords are write-only.
