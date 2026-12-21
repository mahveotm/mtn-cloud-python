# Access and activity reviews

`cloud.audits` verifies the tenant and principal over HTTPS before
reading caller-visible records. The client stays bound to that identity
on token renewal. Use the tenant ID from your approved configuration.

## Separation of duties

```python
from mtn_cloud.models import FeatureGrant

review = cloud.audits.access(
    tenant_id=41,
    expected_user_ids=[9, 10],
    incompatible_role_pairs=[(3, 5)],
    forbidden_feature_pairs=[
        (
            FeatureGrant(code="admin-users", access="full"),
            FeatureGrant(code="operations-approvals", access="full"),
        ),
    ],
)
if not review.complete or review.conflicts:
    print(review.unresolved, review.conflicts)
```

The review checks every visible user, including disabled accounts and
users outside the supplied roster. Use an independent roster to detect
missing accounts. A complete result can still have conflicts.

Feature pairs require effective permissions. Supply
`require_effective_permissions=True` to check their availability even
without a feature rule. The review flags missing evidence in `unresolved`.
If MTN denies access to effective grants, the SDK still checks visible
role assignments. An inconsistent inventory or tenant mismatch raises
an exception.

## Activity reconciliation

```python
activity = cloud.audits.privileged_activity(
    tenant_id=41,
    start="2026-01-01T00:00:00Z",
    end="2026-01-01T23:59:59.999Z",
    approved_event_ids=approved_ids,
)
if not activity.complete or activity.unapproved_event_ids or activity.missing_event_ids:
    print(activity.unresolved, activity.unapproved_event_ids, activity.missing_event_ids)
```

Use timezone-aware datetimes or RFC 3339 strings with up to six
fractional digits. Both endpoints are inclusive and the end must be
in the past or present. Supply lowercase event UUIDs from an independent
approval record. Omitting `approved_event_ids` skips reconciliation.
Passing `[]` approves no events.

The review returns sanitized events sorted by time and ID. If the result
reaches 1,000 events or needs more than 20 pages, use shorter windows.
MTN's activity feed does not establish an actor's historical privileges,
event-level tenant membership or visibility of hidden activity.

Each review includes `evidence_sha256`, a digest for comparing observations.
The activity digest excludes approvals. Retain the approval record separately.
