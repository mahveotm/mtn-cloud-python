# Catalog, applications and Kubernetes

Use `cloud.catalog` to find products, `cloud.catalog_orders` to place a purchase or check a receipt, `cloud.apps` to inspect applications, and `cloud.kubernetes` to inspect or maintain clusters.

## Discover products and choices

`catalog.list()` reads one page. `iter_all()`, `get(item_id)`, `get_by_code(code)` and `get_by_name(name)` account for pagination. Use `catalog.search(item_type="workflow", name_regex="SQL")` to filter all pages locally. A customer-only catalog can omit product codes. Orders require a uniquely named, enabled workflow with the expected code.

```python
from mtn_cloud import MTNCloud

cloud = MTNCloud()
product = cloud.catalog.get_by_code("PoSQLINST01")
for field in cloud.catalog.fields(product.id):
    print(field.name, field.type, field.required, field.depends_on)

plans = cloud.catalog.options(product.id, "plan", group="site", cloud_id=2, project="dev")
versions = cloud.catalog.options(product.id, "pgVersion")
```

Choose exactly one product with `item_id`, `item_code` or `item_name`. For example, `cloud.catalog.options(item_code="PoSQLINST01", field="pgVersion")` resolves the item ID before reading the options. Pass nonsecret choices such as `form_values={"db_engine": "postgres"}` for dependent selectors. These values travel in the request URL. Field metadata excludes defaults and workflow configuration.

### Inspect NFS and SMB access options

File storage supports read-only discovery. This example retrieves the client access choices without ordering a share or changing an export.

```python
for code in ("nfs12", "smb12"):
    share = cloud.catalog.get_by_code(code)
    choices = cloud.catalog.options(
        share.id, "updateType",
        form_values={"updateOnly": "on", "updateClientIps": "on"},
    )
    print(code, [(choice.name, choice.value) for choice in choices])
```

An empty client list allows all IP addresses according to the [provider's file storage guide](https://github.com/mahveotm/terraform-provider-mtncloud/blob/e1dd6646f8375c95c7472a3fc93b3558a3a41d29/docs/guides/file-storage.md). The form describes available settings. It cannot confirm an existing export's owner, quota or current access list.

## Prepare a purchase

Import order classes from `mtn_cloud.models.catalog`. All accept a group, project, network ID, catalog plan, name and root disk size in GiB. Set common placement defaults with `MTNCloudConfig(group="site", cloud_id=2, resource_pool="dev")`. Individual orders and placement-aware selectors can override them with `group`, `cloud_id` and `project`. Use `security_groups` for project group names or IDs. The SDK retains the project default when selecting groups.

| Class | Product and additional settings |
| --- | --- |
| `DatabaseOrder` | `engine="mysql"`, `"postgresql"` or `"mariadb"`, version, allowed CIDRs, optional database name and paired user and password |
| `MongoDBOrder` | Version, admin username and password, explicit IPv4 client networks. Authentication and TLS enabled |
| `ManagedDatabaseOrder` | `engine="mysql"` or `"postgres"`, version, one or three nodes, security groups and administrator credentials |
| `BoostCacheOrder` | Valkey version and administrator credentials |
| `MessagingOrder` | Version, administrator credentials and `engine="rabbitmq"` or `"kafka"`. RabbitMQ requires a one-node form. Kafka requires a security group and at least 100 GiB of root storage |
| `KubernetesOrder` | Self-managed. Specify `cni_provider`, security groups, one or three masters, and the worker count. Three masters require workers and a reserved `virtual_ip` |
| `ContainerEngineOrder` | Version, `cluster_layout` of `single`, `ha3` or `ha5`, security groups, workers, separate pod and service CIDRs, set both `autoscaler_min_nodes` and `autoscaler_max_nodes` to enable autoscaling |

```python
from mtn_cloud.models.catalog import DatabaseOrder

order = DatabaseOrder(
    name="reporting",
    group="site",
    cloud_id=2,
    project="dev",
    network_id=4,
    plan="G2S2",
    root_volume_size=40,
    engine="postgresql",
    version="16",
    allowed_cidrs=("10.0.1.0/24",),
)
preview = cloud.catalog_orders.preview(order)
print(preview)
```

`DatabaseOrder` enables `require_ssl`, `use_host_ssl` and `auto_security_updates` by default. Set `use_host_ssl=False` and `auto_security_updates=False` explicitly to match the Terraform defaults for those flags.

Pass creation passwords directly with `database_password` for a standalone SQL user or `admin_password` for MongoDB, managed databases, Boost Cache and messaging. The SDK wraps these values in `SecretStr` and excludes them from printed orders and model dumps. Use `BoostCacheOrder.from_env(**fields)` to read `MTN_CLOUD_BOOST_CACHE_PASSWORD` when constructing the order. The SQL, MongoDB, managed database and messaging order classes offer the same factory. SQL and messaging orders select the product from `engine`. You can supply a suffixed name such as `password_env="MTN_CLOUD_MYSQL_PASSWORD_DEV"` on a MySQL order. The suffix accepts uppercase letters, digits and underscores. Use only one password source. Changing the variable does not rotate a provisioned password.

Preview performs reads only. It resolves the live placement, options and active form fields. Check the current price and account limits in the console. Set `require_verified_catalog_price=True` on the client configuration to block purchases while verified quotes are unavailable. Placement enforcement also blocks workflow orders because it cannot verify the destination selected by a workflow.

## Submit once and retain the receipt

**The following call can incur charges.** Submission repeats validation, compares the selected preview fields if supplied, and requires verified HTTPS. Passwords are excluded from model dumps and the receipt. Keep the original inputs private.

```python
from pathlib import Path

receipt = cloud.catalog_orders.submit(order, confirm_billable=True, expected=preview)
Path("reporting-receipt.json").write_text(receipt.model_dump_json(), encoding="utf-8")
```

After an interruption, resume with the saved receipt. If a request ended without a unique inventory ID, check **Catalog > Inventory** and `cloud.catalog_orders.iter_all()` for a purchase or partial resources before another submission. Removing a receipt leaves billing and provisioned infrastructure in place.

```python
from mtn_cloud.models.catalog import CatalogReceipt

receipt = CatalogReceipt.model_validate_json(Path("reporting-receipt.json").read_text())
workflow = cloud.catalog_orders.wait(receipt, timeout=1800)
if workflow.execution_id:
    service = cloud.catalog_orders.database_service(
        receipt, execution_id=workflow.execution_id, include_snapshots=True
    )
    for node in service.nodes:
        print(node.instance_id, node.address, node.recovery_points)
```

`catalog_orders.search(item_id=product.id, status="ORDERED", execution_status="success", name_regex="report")` filters all pages. Each filter is optional. Use `get_by_name(name)` when the name uniquely identifies a receipt. `get(order_id)` reads an inventory item. `inspect(receipt)` checks the reported execution and any visible provisioning failures. `wait` polls until workflow completion and raises on failure, unverified execution or timeout. It accepts an inventory ID or a receipt and an optional pinned `execution_id`. An `ORDERED` status alone is insufficient.

The original receipt records `creation_execution_id` when the execution becomes visible, `creation_instance_id` after `verify_vm` confirms a standalone VM and `initial_instance_ids` after the first verified database observation. These are in-memory checks. Save independently verified IDs separately and supply them when resuming. A reloaded self-managed Kubernetes receipt pins its first observed execution.

## Verify service delivery

- `catalog_orders.verify_vm(receipt, execution_id=...)` checks the explicit standalone VM link, name, running status, network, cloud and project.
- `apps.list()` and `apps.get(app_id)` return summaries. `apps.search(name_regex="report")` filters all pages. `apps.observe(app_id, expected_ids=[...], network_id=...)` compares flat and tiered membership and reports additions and missing VMs. Both `added` and `missing` are `None` without a baseline. To follow an order, pass `order_id=receipt` and `execution_id`.
- `database_service` verifies private server addresses. Pin `expected_ids` on later calls and `app_id` for managed databases. Snapshot counts measure inventory only. Test database access and restore separately.
- `kubernetes.verify(receipt, execution_id=...)` verifies self-managed cluster placement and server roles. Retain the first verified result with its `initial_node_roles` and pass `previous=result` to distinguish changes consistent with autoscaling from other membership changes.
- Container Engine, RabbitMQ and Kafka support order tracking only. Verify service readiness and cleanup separately in MTN Cloud.

To inspect a database without a saved receipt, supply the inventory ID, execution ID, product, name and network. Supported product names are `mysql`, `postgres`, `mariadb`, `mongodb`, `boost_cache` and `managed_database`. Only managed databases require `node_count`. Use an independently recorded `app_id` and member IDs to detect drift. The SDK exposes addresses only when `provisioning_status` is `running`.

```python
service = cloud.catalog_orders.database_service(
    123,
    execution_id=456,
    product="managed_database",
    name="reporting",
    network_id=4,
    node_count=1,
    app_id=17,
    expected_ids=[77],
)
```

## Remove a standalone VM

For a standalone database or cache ordered in the current client session, retain the original receipt object and call `verify_vm` after the workflow completes. To authorize permanent removal, pass that object to `catalog_orders.delete_vm(receipt, execution_id=..., confirm_instance_id=...)`. The SDK checks the original execution and linked VM again, then waits for deletion by ID. Use `recovery_protection` for an additional recovery check. Imported, copied and reloaded receipts remain read-only. Managed applications, clusters and messaging orders do not support this operation.

## Kubernetes maintenance

Use `kubernetes.list(exact_name="production")` to find Kubernetes clusters by name. `get(cluster_id, include_updates=True)` returns cluster details with `node_roles` keyed by server ID and `available_updates` keyed by update ID. Omit `include_updates` to skip that extra request or call `updates(cluster_id)` for the offered updates separately. `kubeconfig(cluster_id, uuid=...)` requires verified HTTPS and returns a Pydantic `SecretStr`. Avoid logging or persisting its unwrapped value.

Use `upgrade(cluster_id, uuid=..., current_version=..., update_id=..., target_version=..., confirm=True)` or `configure_autoscaler(cluster_id, uuid=..., current_version=..., group=..., min_nodes=..., max_nodes=..., confirm=True)` for an explicit maintenance operation. Both require a healthy managed cluster, skip a satisfied change, submit at most once and check the same UUID until the new settings are visible. Inspect cluster activity before retrying an interrupted operation.
