# IP pools, domains and peering

## IPv4 address pools

`cloud.ip_pools` supports `list`, `iter_all`, `get`, `get_by_name`, `create`,
`update` and `delete`. Use non-overlapping, inclusive ranges. The update
method takes the pool ID, name and complete desired range list.

```python
from mtn_cloud.models import IPRange

pool = cloud.ip_pools.create(
    "apps",
    ip_ranges=[IPRange(start_address="10.8.0.20", end_address="10.8.0.99")],
    gateway="10.8.0.1",
    netmask="255.255.255.0",
    dns_domain="apps.internal",
)
print(cloud.networks.list_pool_ips(pool.id))
```

## Network domains

`cloud.network_domains` has the same inventory and lifecycle methods.
`get(id)` checks the list for a shared domain when its detail endpoint
returns HTTP 404.

```python
domain = cloud.network_domains.create(
    "apps", fqdn="apps.internal", visibility="private", public_zone=False
)
cloud.network_domains.update(domain.id, description="Private application hosts")
```

For Active Directory, specify `domain_controller=True`, `domain_username`
and a write-only `domain_password` over verified HTTPS. Updates preserve
omitted settings. Pool and domain deletion report acceptance.

## Network peering

`cloud.network_peerings.get(name)` reads the group labels on visible networks
and joins them to router interfaces. The result reports `network_ids` and
`router_ids`. Labels do not identify a hub or topology.

Changes submit MTN catalog workflows. Each router contributes all its internal
networks. Confirm the intended connectivity before changing membership.

```python
peerings = cloud.network_peerings
group = peerings.create("app-mesh", router_ids=[41, 42])
updated = peerings.update(group.name, router_ids=[41, 42, 43])
print(updated.router_ids)
```

Supply `hub_router_id` at creation for a hub and spoke topology. By default
the SDK infers the design from the presence of the hub. You can also pass
`design="full_mesh"` or `design="hub_and_spoke"` to check that choice. Retain the
hub during updates. Groups have 2–29 routers. Changes run in batches of up
to 20 IDs and validate the observed membership after each workflow.
`delete(name)` removes the peering and waits for labels to clear before
you delete its routers.

If confirmation fails after submission, use the exception's `response`
to resume observation with `peerings.wait(name, order_id, router_ids=...)`.
Pass the expected IDs for that batch or an empty list for deletion. If the
receipt was lost, reconcile Catalog Inventory and live membership before
submitting any further order.
