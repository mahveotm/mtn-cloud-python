# Projects

A project is an OpenStack resource pool in a group and cloud. The read-only
`cloud.projects` manager uses the group's attached clouds and
`GET /api/options/zonePools`. It requires no administrative cloud listing.

```python
from mtn_cloud import MTNCloud

with MTNCloud() as cloud:
    for project in cloud.projects.list(group="operations", cloud_id=4):
        print(project.id, project.code, project.name)

    project = cloud.projects.get_by_name("reporting", group="operations", cloud_id=4)
    vm = cloud.instances.get_by_name("worker", project_id=project.id)
    network = cloud.networks.get_by_name(
        "private", cloud_id=project.cloud_id, project_id=project.id
    )
```

Use your own names and IDs. For groups with one attached cloud, omit `cloud_id`.
For multiple clouds, choose an ID from `cloud.groups.get_by_name(name).cloud_ids`.

## Methods

- `discover(*, group=None, cloud_id=None, name_regex=None)` searches attached clouds and sorts by name and ID. An explicit or default cloud restricts the search.
- `list(*, group=None, cloud_id=None, name_regex=None)` returns visible projects. Supply a group name or integer ID.
  Each project includes `id`, `code`, `name`, `cloud_id`, `group_id`, `external_id` and `is_default`.
- `get(project_id=None, *, group=None, cloud_id=None)` accepts an ID such as `214`, a code
  such as `"pool-214"`, or an exact project name. Use an integer to disambiguate a numeric name.
- `get_by_name(name, *, group=None, cloud_id=None)` treats the input as a literal name.

Use `cloud.projects.get()` to resolve the configured group and project. Single-cloud methods require an explicit or configured cloud for multi-cloud groups.

A valid empty options list returns `[]`. Failed discovery raises an exception.
Missing matches raise `NotFoundError`. Ambiguous names and unattached clouds
raise `ValueError`. Project-filtered lookups require membership evidence in
`config.resourcePoolId` for instances or `zonePool.id` for networks.

## Read-only examples

With `MTN_CLOUD_TOKEN` set, run these from the repository root.

```sh
python examples/project_inventory.py --group operations --cloud-id 4
python examples/create_instance.py --group operations --cloud-id 4 --project reporting --plan G1S1
```

The inventory counts confirmed VMs per project and reports unknown membership
separately. The preview uses `provision(dry_run=True)` and makes discovery
requests without creating a VM. Guided provisioning validates project and plan
IDs against the selected scope. The low-level `create()` method accepts
caller-supplied placement IDs directly.
