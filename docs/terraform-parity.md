# Terraform provider field comparison

[Open the complete field comparison (CSV)](terraform-parity.csv)

This comparison covers the Python SDK in this checkout and [MTN Cloud Terraform provider revision e1dd664](https://github.com/mahveotm/terraform-provider-mtncloud/tree/e1dd6646f8375c95c7472a3fc93b3558a3a41d29). It measures whether an application can express each provider input or obtain each output. It does not certify live acceptance, tenant permissions, or identical lifecycle behavior.

## Results

| Schema area | Definitions | Field paths | Direct | Derived | Terraform only |
| --- | ---: | ---: | ---: | ---: | ---: |
| Provider configuration | 1 | 19 | 18 | 1 | 0 |
| Managed resources | 56 | 773 | 708 | 42 | 23 |
| Data sources | 80 | 629 | 604 | 24 | 1 |
| Actions | 2 | 13 | 13 | 0 | 0 |
| Ephemeral resources | 2 | 5 | 5 | 0 | 0 |
| **Total** | **141** | **1,439** | **1,348** | **67** | **24** |

Of 296 required paths, 291 have direct targets. Five use Python composition. Resolve the archive's backing store by name and pass its ID. For initial and existing VM disks, each name and size pair becomes a dictionary entry, such as `{"logs": 20}` for 20 GiB.

## Reading the spreadsheet

Filter `terraform_path` by a prefix such as `resource.instance.` or `data.plans.`. The object names omit the common `mtncloud_` prefix. For a target such as `instances.provision(network_id=...)`, use the manager on an `MTNCloud` client. Capitalized names refer to models or classes. The `flags` column preserves combined roles such as `optional,computed`. Filter for `writeonly` to inspect all 20 write-only inputs.

| Status | Meaning | Example |
| --- | --- | --- |
| `mapped` | A model field, property, parameter or operation exposes the capability. | `data.plans.plans.max_cpu` maps to `ServicePlan.max_cpu`. |
| `derived` | The SDK computes a value or the caller translates, combines or retains values. | `provider.mtncloud.insecure` is the inverse of `MTNCloudConfig.verify_ssl`. |
| `terraform` | Terraform records a value for its own state or change detection. | `resource.instance_settings.restart_trigger` needs a previous value to compare. In Python call `instances.restart()` when that value changes. |

Python uses integer IDs for many Terraform string IDs, timezone-aware datetimes for timestamps, and seconds for timeouts. Generic inventory iterators preserve API order. For reference lists sorted by string ID use `sorted(rows, key=lambda item: str(item.id))`. The notes column records per-field differences.

## Choosing the right operation

- [Configure the client](api-reference/client.md) for rotating credentials, placement, labels and tags. [Tenant and placement checks](api-reference/placements.md) enforce access restrictions independently of default selections.
- [Find projects](api-reference/projects.md), [list plans available to your tenant](api-reference/plans.md) and [preview VM provisioning](api-reference/instances.md#explicit-vm-placement). Supply `network_id` to use the explicit OpenStack request. A VM can be running before the SDK applies a requested stopped or suspended state.
- [Manage networks](api-reference/networks.md) and [review peering](api-reference/network-services.md). [Load balancer](api-reference/load-balancers.md) discovery can start a remote MTN task.
- [Preview service orders and check delivery](api-reference/catalog.md). Keep the original receipt for supported VM deletion flows. Reloading a receipt permits observation. The SDK declines orders when verified pricing is required and no authoritative price is available.
- [Protect deletions with recovery evidence](api-reference/recovery.md) and [confirm block volume removal](api-reference/volumes.md). The recovery verifier runs separately and supplies signed records. The application retains policies and receipts across processes.
- [Review identities and activity](api-reference/audits.md) and [manage credentials](api-reference/identity.md). Python callers control the lifetime of secrets and kubeconfig data after retrieval.

The 24 Terraform-only fields comprise 12 write-only version counters, 10 `allow_forget` flags, the restart trigger and the constant MOS data source ID. Rotate credentials explicitly. Discarding a catalog receipt leaves running services and billing unchanged. The SDK does not keep a Terraform state file, reconcile drift on a schedule, or run a plan and apply cycle.

## How the comparison was checked

The provider's compiled protocol v6 `GetProviderSchema` response supplied the field names, types and flags. The inventory includes each block or collection and its children, with 229 nested paths. Each schema path was matched once to a Python target or a Terraform-specific explanation. The comparison checked for missing, duplicate and unexpected keys. SDK model and method inspection, offline tests and mocked requests checked the mappings.

The schema does not encode every validator, permission, replacement rule or asynchronous service outcome. Recheck the pinned revision and rerun the comparison when the provider changes. Live creation, updates, restores and deletion require separately authorized acceptance tests.
