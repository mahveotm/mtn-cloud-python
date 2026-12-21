# Tenant and placement controls

Use a separate client for work that must stay within a tenant or approved set of projects. The client loads its token from `MTN_CLOUD_TOKEN` in these examples. Identity checks require a verified HTTPS console. They run before the first authenticated request and again on a replacement token.

```python
from mtn_cloud import MTNCloud, MTNCloudConfig

config = MTNCloudConfig(
    expected_tenant_id=41,
    allowed_principal_ids=(9, 10),
    require_verified_catalog_price=True,
)
with MTNCloud(config=config) as cloud:
    print(cloud.projects.list(group="site"))
```

The principal and tenant come from `/api/whoami`. An identity mismatch blocks the request. Unrestricted clients retain lazy authentication. Set `MTN_CLOUD_EXPECTED_TENANT_ID`, `MTN_CLOUD_ALLOWED_PRINCIPAL_IDS` (a JSON array), or `MTN_CLOUD_REQUIRE_VERIFIED_CATALOG_PRICE` to configure the same controls from the environment.

## Pin a placement policy

Use a trusted SHA-256 value supplied independently of the policy file. The SDK accepts the provider's JSON format. Each entry binds one group, cloud and project to its approved networks and storage endpoints.

```json
{
  "tenant_id": 41,
  "console_origin": "https://console.cloud.mtn.ng",
  "expires_at": "2027-06-01T00:00:00Z",
  "placements": [
    {
      "group_id": 1, "cloud_id": 2, "project_id": 3,
      "network_ids": [4], "network_cidrs": ["10.20.0.0/24"],
      "storage_origins": ["https://storage.example.org"],
      "owner": "platform", "evidence_ref": "CHG-42", "approval_id": "A-7"
    }
  ]
}
```

```python
import os
from mtn_cloud import PlacementPolicy

policy = PlacementPolicy.load(
    "placement.json", sha256=os.environ["APPROVED_PLACEMENT_SHA256"]
)
with MTNCloud(config=MTNCloudConfig(placement_policy=policy)) as cloud:
    review = cloud.placements.review(project_ids=[3])
    for item in review.exceptions:
        print(item.kind, item.id, item.status, item.reason)
    if not review.complete or review.exceptions:
        raise RuntimeError("Check project placement before proceeding")
```

A loaded file is checked again on requests. A changed digest, expired policy or different console blocks use. Ambiguous scope and unreadable evidence require investigation. Review results cover caller-visible inventory.

With a policy configured, VM, network and storage registration writes require verifiable placement. The SDK checks current resources by ID and confirms the project through the group's cloud and pool inventory. New networks need an exact CIDR match. Explicit network IDs take precedence. Storage servers cannot override the approved endpoint.

For a VM use [explicit network provisioning](instances.md#explicit-vm-placement) and wait for confirmation. Workflows, public addresses and automatic backups have separate destinations. Placement mode blocks these operations and disables automatic backup on new VMs. Credential and Cypher operations remain available. Other writes, including catalog orders and task-backed load balancer reads, are blocked when their destination cannot be checked. These controls apply to this SDK client. Restrict tenant permissions separately.

## Configure a policy by path

Supply `placement_policy_file` and `placement_policy_sha256` together in `MTNCloudConfig` or set `MTN_CLOUD_PLACEMENT_POLICY_FILE` and `MTN_CLOUD_PLACEMENT_POLICY_SHA256`. Choose this pair or a `placement_policy` object. The SDK verifies the exact bytes on load and rechecks them for authenticated operations. A guarded network's existing CIDR cannot change.

Read `review.project_ids`, `review.policy_sha256` and `review.exception_codes` for the selected project IDs, pinned digest and compact exception strings. Policies created entirely in memory have no source digest. Require both `review.complete` and an empty exceptions list.
