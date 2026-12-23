"""Recovery evidence and snapshot serialization."""

import base64
import json
from datetime import datetime, timedelta, timezone

import pytest

from mtn_cloud.exceptions import ForbiddenError, MTNCloudError, ResourceConflictError
from mtn_cloud.models.recovery import RecoveryPolicy

VM = {"instance": {"id": 1, "containers": [2], "status": "stopped"}}
SNAP = {"id": 8, "name": "safe", "status": "available", "zone": {"id": 3}}
IDLE = {"restores": []}
INVENTORY = {"snapshots": [SNAP]}


def test_snapshot_lifecycle(sdk, mock_http):
    mock_http.get.side_effect = [
        IDLE,
        VM,
        {"snapshots": []},
        INVENTORY,
        INVENTORY,
        IDLE,
        VM,
        INVENTORY,
        {"snapshots": []},
    ]
    mock_http.put.return_value = {"success": True}
    snap = sdk.instances.create_snapshot(1, "safe")
    assert snap.cloud_id == 3 and sdk.instances.list_snapshots(1, exact_name="safe") == [snap]
    assert sdk.instances.delete_snapshot(1, 8, expected_name="safe")
    mock_http.delete.assert_called_once_with("/snapshots/8")


def test_snapshot_rejects_ambiguous_completion(sdk, mock_http):
    mock_http.get.side_effect = [
        IDLE,
        VM,
        INVENTORY,
        IDLE,
        VM,
        {"snapshots": []},
        {"snapshots": [SNAP, dict(SNAP, id=9)]},
    ]
    mock_http.put.return_value = {"success": True}
    with pytest.raises(ValueError, match="nonempty"):
        sdk.instances.create_snapshot(1, "SAFE")
    with pytest.raises(ResourceConflictError, match="ambiguous"):
        sdk.instances.create_snapshot(1, "safe")
    mock_http.put.assert_called_once()


def test_restore_checks_confirmation_and_locks_out_replay(sdk, mock_http):
    restore = sdk.instances.restore_snapshot
    mock_http.get.side_effect = [IDLE, VM, INVENTORY, IDLE, VM, INVENTORY]
    with pytest.raises(ValueError):
        restore(1, 8, snapshot_name="safe", confirm="yes")
    with pytest.raises(ResourceConflictError, match="identity"):
        restore(1, 8, snapshot_name="other", confirm="RESTORE 1/8")
    mock_http.put.return_value = {"success": True}
    assert restore(1, 8, snapshot_name="safe", confirm="RESTORE 1/8")
    with pytest.raises(ResourceConflictError, match="already"):
        sdk.instances.delete_snapshot(1, 8)
    mock_http.put.assert_called_once_with("/instances/1/revert-snapshot/8")
    mock_http.delete.assert_not_called()


def test_restore_requires_idle_stopped_vm_and_settled_snapshot(sdk, mock_http):
    mock_http.get.side_effect = [
        {"restores": [{"id": 7, "status": "running"}]},
        IDLE,
        {"instance": dict(VM["instance"], status="running")},
        IDLE,
        VM,
        {"snapshots": [dict(SNAP, status="pending")]},
    ]
    for reason in ("outstanding", "stopped", "settled"):
        with pytest.raises(ResourceConflictError, match=reason):
            sdk.instances.revert_snapshot(1, 8)
    mock_http.put.assert_not_called()


@pytest.fixture
def evidence(tmp_path, sdk):
    keys = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    key = keys.Ed25519PrivateKey.generate()

    def encode(data):
        return base64.urlsafe_b64encode(data).rstrip(b"=")

    policy = RecoveryPolicy(
        instance_id=1,
        project_id=2,
        backup_id=3,
        review_id="a" * 16,
        evidence_public_key=encode(key.public_key().public_bytes_raw()).decode(),
        backup_record_file=tmp_path / "backup",
        drill_record_file=tmp_path / "drill",
        max_rpo_minutes=60,
        max_rto_minutes=10,
        max_drill_age_days=2,
    )
    now = datetime.now(timezone.utc)
    point = now - timedelta(minutes=20)

    def sign(kind, path, **claims):
        header = {"alg": "Ed25519", "typ": f"mtncloud-{kind}-v1+jws"}
        payload = dict(
            console_origin=sdk.config.url,
            tenant_id=4,
            instance_id=1,
            project_id=2,
            backup_id=3,
            review_id=policy.review_id,
            volume_ids=[6],
            point_id="p",
            issued_at=now,
            expires_at=now + timedelta(hours=1),
            **claims,
        )
        data = b".".join(encode(json.dumps(obj, default=str).encode()) for obj in (header, payload))
        path.write_bytes(data + b"." + encode(key.sign(data)))

    sign(
        "backup", policy.backup_record_file, consistent_at=point, successful=True, independent=True
    )
    sign(
        "drill",
        policy.drill_record_file,
        target_instance_id=8,
        isolated=True,
        expected_sha256="a" * 64,
        restored_sha256="a" * 64,
        application_read_ok=True,
        interrupted_at=point + timedelta(minutes=2),
        recovered_through=point,
        validated_at=point + timedelta(minutes=6),
    )
    return policy


def test_signed_review_requires_live_volume_evidence(sdk, mock_http, evidence):
    disks = [{"id": 6, "rootVolume": True}]
    vm = dict(
        VM["instance"],
        accountId=4,
        cloud={"id": 1},
        config={"resourcePoolId": "pool-2"},
        volumes=disks,
        containerDetails=[{"id": 2, "server": {"id": 5, "volumes": disks}}],
    )
    mock_http.get.side_effect = [
        {"instance": vm},
        IDLE,
        {"instance": vm},
        IDLE,
        {"instance": dict(vm, containerDetails=[])},
        MTNCloudError("unavailable"),
        {"instance": dict(vm, accountId=7)},
    ]
    result = sdk.recovery.readiness(evidence)
    assert result.ready and (result.observed_rpo_minutes, result.observed_rto_minutes) == (2, 4)
    mock_http.verify_tenant.assert_called_once_with(4)
    strict = sdk.recovery.readiness(evidence.model_copy(update={"max_rto_minutes": 3}))
    assert strict.complete and not strict.ready and strict.violations == ["rto_exceeded"]
    unknown = sdk.recovery.readiness(evidence)
    assert not unknown.complete and set(unknown.unresolved) == {
        "instance_unverified",
        "volume_coverage_unverified",
        "restore_idle_unverified",
    }
    with pytest.raises(ForbiddenError):
        sdk.recovery.readiness(evidence)


def test_invalid_evidence_stops_before_cloud_reads(sdk, mock_http, evidence):
    evidence.backup_record_file.write_bytes(evidence.drill_record_file.read_bytes())
    with pytest.raises(ValueError, match="Invalid signed backup"):
        sdk.recovery.readiness(evidence)
    mock_http.get.assert_not_called()


def test_protected_deletion_requires_original_policy_and_ready_review(
    sdk, mock_http, tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from mtn_cloud.exceptions import NotFoundError

    policy = RecoveryPolicy(
        instance_id=1,
        project_id=2,
        backup_id=3,
        review_id="a" * 16,
        evidence_public_key="a" * 43,
        backup_record_file=tmp_path / "backup",
        drill_record_file=tmp_path / "drill",
        max_rpo_minutes=60,
        max_rto_minutes=10,
        max_drill_age_days=2,
    )
    sdk.config.recovery_protection = (policy,)
    with pytest.raises(ForbiddenError, match="override"):
        sdk.instances.delete(1, recovery_protection=policy.model_copy(update={"backup_id": 9}))
    review = SimpleNamespace(ready=False, violations=["rpo_exceeded"], unresolved=[])

    def readiness(self, selected):
        assert selected == policy
        return review

    monkeypatch.setattr("mtn_cloud.resources.recovery.RecoveryResource.readiness", readiness)
    mock_http.get.side_effect = [VM, VM, NotFoundError("gone")]
    with pytest.raises(ForbiddenError, match="rpo_exceeded"):
        sdk.instances.delete(1, force=True)
    mock_http.delete.assert_not_called()
    review.ready = True
    assert sdk.instances.delete(1)
    mock_http.delete.assert_called_once()
