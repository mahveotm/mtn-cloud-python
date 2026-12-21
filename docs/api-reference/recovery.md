# Snapshots and recovery readiness

## Manage VM snapshots

Use `cloud.instances.list_snapshots(instance_id)` for the full inventory. Mutations serialize per VM within a client and check for outstanding restores. The account needs permission to read restore inventory. Some VM types do not support snapshots.

```python
vm = cloud.instances.get_by_name("reports", project_id=3)
point = cloud.instances.create_snapshot(vm.id, "before-migration", timeout=900)
print(point.id, point.status)
```

Creation waits for a new matching snapshot. Use `delete_snapshot(vm.id, point.id, expected_name=point.name)` to remove that snapshot. **Rollback overwrites the current disk state.** Stop the single-workload VM and verify the recovery point before calling `restore_snapshot(vm.id, point.id, snapshot_name=point.name, confirm=approved_confirmation)`. The confirmation is the literal `RESTORE instance_id/snapshot_id` with the two reviewed numeric IDs, for example `RESTORE 12/54`. A true return value indicates submission. Check MTN activity for completion. After a rollback attempt this client blocks further snapshot operations on that VM. Open a new client only after confirming the outcome.

## Check signed backup and drill records

Install `mtn-cloud[crypto]`. Ask an independent verifier for two compact JWS files signed with Ed25519, one for the backup and one for the restore drill. Obtain the public key and review challenge from an independent trusted source. The SDK checks the evidence without running a backup or a restore.

```python
import os
from mtn_cloud.models import RecoveryPolicy

policy = RecoveryPolicy(
    instance_id=12, project_id=3, backup_id=42,
    evidence_public_key=os.environ["RECOVERY_PUBLIC_KEY"],
    review_id=os.environ["RECOVERY_REVIEW_ID"],
    backup_record_file="backup.jws", drill_record_file="drill.jws",
    max_rpo_minutes=15, max_rto_minutes=60, max_drill_age_days=7,
)
review = cloud.recovery.readiness(policy)
print(review.ready, review.violations, review.unresolved)
```

Records must agree on tenant, console, project, VM, disk IDs, backup series and review challenge. The VM and server must report matching disk inventories and a single root. The review checks freshness, isolation, checksums, application read success, recovery point and recovery time. Invalid signatures or scope raise an error. Incomplete observations make `ready` false.

### Signed record format

Each file can be up to 64 KiB. The protected header contains only `alg` and `typ`. Set `alg` to `Ed25519` and use the record type below. Encode the public key as unpadded base64url.

Both payloads require `console_origin`, `tenant_id`, `project_id`, `instance_id`, `volume_ids`, `backup_id`, `point_id`, `review_id`, `issued_at` and `expires_at`. Include a time zone on every timestamp.

| Header `typ` | Additional required fields |
| --- | --- |
| `mtncloud-backup-v1+jws` | `consistent_at`, `successful`, `independent` |
| `mtncloud-drill-v1+jws` | `target_instance_id`, `isolated`, `expected_sha256`, `restored_sha256`, `application_read_ok`, `interrupted_at`, `recovered_through`, `validated_at` |

## Protect VM deletion

Pass `recovery_protection=policy` to `cloud.instances.delete(instance_id, ...)` to require fresh verification and wait for confirmed removal. A per-call policy applies to that deletion. To protect the VM throughout a client session, configure `MTNCloudConfig(recovery_protection=(policy,))`. The client accepts one policy per VM and rejects a conflicting per-call override. The SDK repeats the review at deletion time and reports `signed_external` as its evidence source. Persist the policy in your application and supply it whenever you open a new client. Other clients and console users remain governed by their own permissions.
