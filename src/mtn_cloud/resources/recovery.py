"""VM recovery checks and serialized snapshot operations."""

from __future__ import annotations

import base64
import hashlib
import json
import math
from datetime import datetime, timedelta, timezone
from importlib import import_module
from pathlib import Path
from typing import Any, TypeVar

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool

from mtn_cloud.exceptions import ForbiddenError, MTNCloudError, ResourceConflictError
from mtn_cloud.http import HTTPClient
from mtn_cloud.models.recovery import RecoveryPolicy, RecoveryReadiness
from mtn_cloud.models.snapshot import Snapshot
from mtn_cloud.placement import ID, _unique, https_origin
from mtn_cloud.resources._managed import positive_id
from mtn_cloud.resources.backups import BackupsResource
from mtn_cloud.resources.base import BaseResource, validate_polling, wait_for


class _Claims(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    console_origin: str
    tenant_id: ID
    project_id: ID
    instance_id: ID
    volume_ids: list[ID] = Field(min_length=1)
    backup_id: ID
    point_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    review_id: str
    issued_at: AwareDatetime
    expires_at: AwareDatetime


class _Backup(_Claims):
    consistent_at: AwareDatetime
    successful: StrictBool
    independent: StrictBool


class _Drill(_Claims):
    target_instance_id: ID
    isolated: StrictBool
    expected_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    restored_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    application_read_ok: StrictBool
    interrupted_at: AwareDatetime
    recovered_through: AwareDatetime
    validated_at: AwareDatetime


C = TypeVar("C", bound=_Claims)


def _decode(encoded: bytes) -> bytes:
    data = base64.urlsafe_b64decode(encoded + b"=" * (-len(encoded) % 4))
    if base64.urlsafe_b64encode(data).rstrip(b"=") != encoded:
        raise ValueError("Noncanonical recovery evidence")
    return data


def _read(path: Path) -> bytes:
    if not path.is_file():
        raise ValueError("Expected a regular recovery record file")
    with path.open("rb") as stream:
        data = stream.read(65537)
    if len(data) > 65536:
        raise ValueError("Recovery record exceeds 64 KiB")
    return data.strip()


def _verify(compact: bytes, policy: RecoveryPolicy, kind: str, model: type[C]) -> C:
    try:
        keys = import_module("cryptography.hazmat.primitives.asymmetric.ed25519")
        invalid_signature = import_module("cryptography.exceptions").InvalidSignature
    except ImportError:
        raise ImportError("Install mtn-cloud[crypto] for recovery verification") from None
    try:
        header, payload, signature = compact.split(b".")
        key = keys.Ed25519PublicKey.from_public_bytes(_decode(policy.evidence_public_key.encode()))
        key.verify(_decode(signature), header + b"." + payload)
        if json.loads(_decode(header).decode(), object_pairs_hook=_unique) != {
            "alg": "Ed25519",
            "typ": f"mtncloud-{kind}-v1+jws",
        }:
            raise ValueError
        return model.model_validate(
            json.loads(_decode(payload).decode(), object_pairs_hook=_unique)
        )
    except (invalid_signature, ValueError, TypeError):
        raise ValueError(f"Invalid signed {kind} record") from None


def _covers(vm: dict[str, Any], ids: list[int]) -> bool:
    details = vm.get("containerDetails") or []
    if len(details) != 1:
        return False
    root = None
    for disks in (vm.get("volumes") or [], (details[0].get("server") or {}).get("volumes") or []):
        if any(
            type(d.get("rootVolume")) is not bool or type(d.get("id")) is not int for d in disks
        ):
            return False
        roots = [d["id"] for d in disks if d["rootVolume"]]
        if len(roots) != 1 or root not in (None, roots[0]) or sorted(d["id"] for d in disks) != ids:
            return False
        root = roots[0]
    return True


class _Snapshots(BaseResource[Snapshot]):
    _model = Snapshot
    _list_key = "snapshots"
    _name = "snapshot"


class RecoveryResource:
    """Verify external recovery evidence and keep VM snapshot mutations mutually exclusive."""

    def __init__(self, http: HTTPClient) -> None:
        self._http = http

    def _idle(self, instance_id: int) -> None:
        if instance_id in self._http.pending_restores:
            raise ResourceConflictError(
                "Restore already requested. Confirm completion in MTN before reopening the client."
            )
        for restore in BackupsResource(self._http).list_restores():
            if (restore.instance or {}).get("id") in (None, 0, instance_id) and (
                restore.status or ""
            ).upper() not in {
                "SUCCESS",
                "SUCCEEDED",
                "COMPLETE",
                "COMPLETED",
                "FAILED",
                "CANCELLED",
                "CANCELED",
            }:
                raise ResourceConflictError("Check outstanding restores before changing snapshots")

    def readiness(self, policy: RecoveryPolicy) -> RecoveryReadiness:
        """Verify compact Ed25519 records against the current project, VM and both disk inventories."""
        raw_backup = _read(policy.backup_record_file)
        raw_drill = _read(policy.drill_record_file)
        backup = _verify(raw_backup, policy, "backup", _Backup)
        drill = _verify(raw_drill, policy, "drill", _Drill)
        ids = sorted(backup.volume_ids)
        if len(set(ids)) != len(ids) or ids != sorted(drill.volume_ids):
            raise ValueError("Backup and drill disk identities must agree")
        for record in (backup, drill):
            if (
                record.console_origin != https_origin(self._http.config.url)
                or record.tenant_id != backup.tenant_id
                or record.instance_id != policy.instance_id
                or record.project_id != policy.project_id
                or record.backup_id != policy.backup_id
                or record.review_id != policy.review_id
            ):
                raise ValueError("Recovery evidence does not match review scope")
        self._http.verify_tenant(backup.tenant_id)
        vm = self._http.get(f"/instances/{policy.instance_id}", sensitive=True).get("instance", {})
        if (
            vm.get("id") != policy.instance_id
            or vm.get("accountId") != backup.tenant_id
            or (vm.get("tenant") or {}).get("id", backup.tenant_id) != backup.tenant_id
            or not (vm.get("cloud") or {}).get("id")
            or str((vm.get("config") or {}).get("resourcePoolId")).removeprefix("pool-")
            != str(policy.project_id)
        ):
            raise ForbiddenError("Cannot verify recovery source in this tenant and project")
        if self._http.config.placement_policy:
            self._http.config.placement_policy.instance(self._http, vm)
        gaps = []
        details = vm.get("containerDetails") or []
        if (
            vm.get("status") not in ("running", "stopped")
            or len(details) != 1
            or not details[0].get("id")
            or [details[0]["id"]] != vm.get("containers")
            or not (details[0].get("server") or {}).get("id")
        ):
            gaps.append("instance_unverified")
        if not _covers(vm, ids):
            gaps.append("volume_coverage_unverified")
        lock = self._http.recovery_locks[policy.instance_id]
        if not lock.acquire(blocking=False):
            gaps.append("recovery_in_progress")
        else:
            try:
                self._idle(policy.instance_id)
            except MTNCloudError:
                gaps.append("restore_idle_unverified")
            finally:
                lock.release()
        if raw_backup != _read(policy.backup_record_file) or raw_drill != _read(
            policy.drill_record_file
        ):
            raise ResourceConflictError("Recovery evidence changed during verification")
        now = datetime.now(timezone.utc)
        if (
            not backup.consistent_at <= backup.issued_at <= now
            or not drill.recovered_through
            <= drill.interrupted_at
            <= drill.validated_at
            <= drill.issued_at
            <= now
            or any(r.expires_at <= r.issued_at for r in (backup, drill))
            or backup.point_id == drill.point_id
            and backup.consistent_at != drill.recovered_through
        ):
            raise ValueError("Inconsistent or future recovery timestamps")
        age = math.ceil((now - backup.consistent_at).total_seconds() / 60)
        rpo = math.ceil((drill.interrupted_at - drill.recovered_through).total_seconds() / 60)
        rto = math.ceil((drill.validated_at - drill.interrupted_at).total_seconds() / 60)
        checks = {
            "backup_record_expired": now < backup.expires_at,
            "drill_record_expired": now < drill.expires_at,
            "backup_failed": backup.successful,
            "backup_not_independent": backup.independent,
            "backup_too_old": age <= policy.max_rpo_minutes,
            "drill_too_old": now - drill.validated_at <= timedelta(days=policy.max_drill_age_days),
            "drill_not_isolated": drill.isolated and drill.target_instance_id != policy.instance_id,
            "checksum_mismatch": drill.expected_sha256 == drill.restored_sha256,
            "application_read_failed": drill.application_read_ok,
            "rpo_exceeded": rpo <= policy.max_rpo_minutes,
            "rto_exceeded": rto <= policy.max_rto_minutes,
        }
        violations = [code for code, passed in checks.items() if not passed]
        digest = ".".join(hashlib.sha256(data).hexdigest() for data in (raw_backup, raw_drill))
        return RecoveryReadiness(
            ready=not gaps and not violations,
            complete=not gaps,
            backup_age_minutes=age,
            observed_rpo_minutes=rpo,
            observed_rto_minutes=rto,
            backup_consistent_at=backup.consistent_at,
            drill_validated_at=drill.validated_at,
            evidence_sha256=hashlib.sha256(digest.encode()).hexdigest(),
            violations=violations,
            unresolved=gaps,
        )

    def snapshots(self, instance_id: int) -> list[Snapshot]:
        manager = _Snapshots(self._http)
        manager._path = f"/instances/{positive_id(instance_id)}/snapshots"
        return list(manager.iter_all())

    def _stable(self, instance_id: int, *, stopped: bool = False) -> None:
        self._idle(instance_id)
        vm = self._http.get(f"/instances/{instance_id}", sensitive=True).get("instance", {})
        if (
            vm.get("id") != instance_id
            or len(vm.get("containers") or []) != 1
            or len(vm.get("containerDetails") or []) > 1
            or vm.get("status") not in (("stopped",) if stopped else ("running", "stopped"))
        ):
            raise ResourceConflictError(
                "Expected a stopped single workload"
                if stopped
                else "Expected a stable single workload"
            )

    def create_snapshot(
        self, instance_id: int, name: str, description: str | None, timeout: float
    ) -> Snapshot:
        validate_polling(timeout)
        with self._http.recovery_locks[positive_id(instance_id)]:
            self._stable(instance_id)
            before = self.snapshots(instance_id)
            if not name.strip() or any(
                (s.name or "").casefold() == name.casefold() for s in before
            ):
                raise ValueError("A new nonempty snapshot name is required")
            known = {s.id for s in before}
            reply = self._http.put(
                f"/instances/{instance_id}/snapshot",
                json={"snapshot": {"name": name, "description": description or ""}},
            )
            if reply.get("success") is not True:
                raise MTNCloudError(
                    "Unconfirmed snapshot request. Check inventory before retrying."
                )
            observed: int | None = None

            def read() -> Snapshot | None:
                nonlocal observed
                matches = [
                    s
                    for s in self.snapshots(instance_id)
                    if s.id not in known
                    and s.name == name
                    and (s.description or "") == (description or "")
                ]
                if not matches:
                    return None
                if len(matches) != 1 or observed not in (None, matches[0].id):
                    raise ResourceConflictError("Snapshot identity changed or is ambiguous")
                observed = matches[0].id
                if (matches[0].status or "").lower() in ("failed", "error"):
                    raise MTNCloudError(f"Snapshot {observed} failed")
                return matches[0]

            saved = wait_for(
                read,
                lambda s: s is not None and (s.status or "").lower() in ("complete", "available"),
                timeout=timeout,
                description=f"snapshot {name} on instance {instance_id}",
            )
            assert saved is not None
            return saved

    def change_snapshot(
        self,
        instance_id: int,
        snapshot_id: int,
        *,
        revert: bool,
        expected_name: str | None = None,
        timeout: float = 600,
    ) -> bool:
        validate_polling(timeout)
        with self._http.recovery_locks[positive_id(instance_id)]:
            self._stable(instance_id, stopped=revert)
            snap = next((s for s in self.snapshots(instance_id) if s.id == snapshot_id), None)
            if not snap or not snap.name or expected_name not in (None, snap.name):
                raise ResourceConflictError("Verify snapshot identity on this VM")
            if (snap.status or "").lower() not in (
                ("complete", "available")
                if revert
                else ("complete", "available", "failed", "error")
            ):
                raise ResourceConflictError("Snapshot has not settled")
            if revert:
                if self._http.config.placement_policy:
                    raise ForbiddenError("Cannot verify restore placement")
                self._http.pending_restores.add(instance_id)
                reply = self._http.put(f"/instances/{instance_id}/revert-snapshot/{snapshot_id}")
                if reply.get("success") is not True:
                    raise MTNCloudError("Restore submission unconfirmed. Check MTN activity.")
            else:
                self._http.delete(f"/snapshots/{snapshot_id}")
                wait_for(
                    lambda: self.snapshots(instance_id),
                    lambda rows: all(s.id != snapshot_id for s in rows),
                    timeout=timeout,
                    description=f"snapshot {snapshot_id} deletion",
                )
            return True
