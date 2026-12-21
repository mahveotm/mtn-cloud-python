# Load balancers and TLS certificates

`cloud.load_balancers` uses MTN's public `lboperate.terraform` task. **Even
inventory reads submit task executions.** Use a principal with access to
the task and to the selected private network. Provisioning and public
addresses may incur charges.

`list(network_id, name=None)` checks the complete inventory and reads
each balancer. `get_by_name(name, network_id=...)` requires one exact
match. `get(network_id, load_balancer_id)` returns the listener, pool,
member and monitor snapshot. Network IDs are positive integers. The
editor's object IDs are opaque strings.

## Route private HTTP traffic

Choose a network with one subnet and a backend that can receive HTTP
traffic from the balancer. This example creates resources.

```python
lbs = cloud.load_balancers
network_id = 123
lb = lbs.create("app", network_id=network_id)
pool = lbs.create_pool(network_id, lb.id, name="backends", protocol="HTTP")
member = lbs.create_member(
    network_id, lb.id, pool.id, name="app-01", address="10.20.0.12", port=8080
)
monitor = lbs.create_health_monitor(
    network_id, lb.id, pool.id, name="http", type="HTTP",
    delay=10, timeout=3, max_retries=2,
)
listener = lbs.create_listener(
    network_id, lb.id, name="http", protocol="HTTP", port=80, default_pool_id=pool.id
)
print(lb.vip_address, lbs.get(network_id, lb.id).operating_status)
```

The manager serializes writes and checks a fresh snapshot for the expected
settings. Confirm application traffic separately, particularly for
`UDP-CONNECT`, which can report an online backend when ICMP is filtered.
After a timeout inspect the recorded job, network inventory and any
`request_id` or `object_id` in the exception's `response` before retrying.

## Update and remove components

All component methods start with `network_id, load_balancer_id`.
Supply the parent pool ID before a member or monitor ID. Update methods
preserve omitted settings.

| Component | Operations |
| --- | --- |
| Balancer | `update(..., name=...)` renames it. `delete(...)` requires no listeners or pools. |
| Pool | `create_pool`, `update_pool`, `delete_pool`. Protocols include HTTP, HTTPS, TCP and UDP. Algorithms include ROUND_ROBIN, LEAST_CONNECTIONS and SOURCE_IP. |
| Member | `create_member`, `update_member`, `delete_member`. Set `weight=0` or `enabled=False` explicitly to drain a backend. |
| Monitor | `create_health_monitor`, `update_health_monitor`, `delete_health_monitor`. Use HTTP, TCP, PING or UDP-CONNECT. Timeout must be shorter than delay. Both use seconds. |
| Listener | `create_listener`, `update_listener`, `delete_listener`. For TERMINATED_HTTPS choose an HTTP pool and a console TLS container reference. For HTTPS passthrough configure TLS on the backends. |

For grouped membership call `create_member_group(network_id, lb.id, pool.id, target="instance:42", port=8080)`.
A target can also be a cluster role such as `cluster:12:kube-worker`.
Use `get_member_group(..., target=...)` to review the members. Pass their
IDs as `member_ids` to `delete_member_group(..., target=..., member_ids=...)`.
The manager refuses to delete a changed group.

Append HTTP policies in order. For example, with an existing listener
and a second HTTP pool on the same balancer, run the following.

```python
policy = lbs.create_l7_policy(
    network_id, lb.id, listener.id, name="api", position=1,
    path_prefix="/api/", action="REDIRECT_TO_POOL", redirect_pool_id=api_pool.id,
)
```

Use `host` for an exact hostname or combine it with `path_prefix`.
Other actions include `REJECT` and `REDIRECT_TO_URL` with an absolute
`redirect_url`. Remove policies in reverse order with
`delete_l7_policy(network_id, lb.id, listener.id, policy.id)`.
Then remove listeners, monitors and members before deleting pools.

## Public address

`list_floating_ip_pools(network_id)` returns external pool IDs and names.
`attach_floating_ip(network_id, lb.id, pool_id=...)` checks router connectivity,
allocates a public IP and verifies the binding. Record the returned address.
Inspect it with `get_floating_ip(network_id, lb.id)`. Calling
`detach_floating_ip(network_id, lb.id, expected_address=address)` **releases**
the allocation and refuses a different address.

## Certificate inventory and rotation

`cloud.ssl_certificates` supports `list`, `iter_all`, `get` and `get_by_name`.
Use `discover(name="app-tls")` to list all exact matches in ID order.
Install `mtn-cloud[crypto]` for uploads. Supply the leaf and optional public
intermediate chain separately from the matching unencrypted private key.
The SDK checks the validity period, host and key before uploading over verified HTTPS.

```python
cert = cloud.ssl_certificates.create(
    "app-tls", domain_name="app.example.com",
    certificate_pem=leaf, private_key_env="MTN_CLOUD_TLS_KEY", chain_pem=chain,
)
```

Choose either `private_key_env` with a variable starting with `MTN_CLOUD_TLS_`
or `private_key` with a PEM string or `SecretStr`. Rotation accepts the same options.
Use `update(cert.id, name=..., domain_name=..., certificate_pem=..., private_key_env=...)`
for an internal certificate with a visible SHA-256 fingerprint. Check the
chain served at the endpoint independently. A certificate inventory ID is
distinct from the listener's `tls_certificate_ref`. Remove dependencies
before `delete(cert.id, expected_name=cert.name)`.
