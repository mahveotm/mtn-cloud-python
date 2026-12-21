"""Compare visible projects, interfaces, networks and storage endpoints with one policy."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Any

from mtn_cloud.exceptions import ForbiddenError, MTNCloudError
from mtn_cloud.http import HTTPClient
from mtn_cloud.models.base import Resource
from mtn_cloud.models.instance import Instance
from mtn_cloud.models.placement import PlacementObservation, PlacementReview
from mtn_cloud.placement import Placement, https_origin
from mtn_cloud.resources._compute import network_ids
from mtn_cloud.resources._managed import unique_ids
from mtn_cloud.resources.base import BaseResource
from mtn_cloud.resources.projects import ProjectsResource


class _Inventory(BaseResource[Resource]):
    _model = Resource
    _sensitive = True


class PlacementsResource:
    """Check each detail response, including the policy's explicitly pinned networks."""

    def __init__(self, http: HTTPClient) -> None:
        self._http = http

    def _details(self, path: str, key: str) -> Iterator[tuple[int, dict[str, Any]]]:
        manager = _Inventory(self._http)
        manager._path = path
        manager._list_key = key + "s"
        for rid in sorted(item.id for item in manager.iter_all()):
            item = self._http.get(f"{path}/{rid}", sensitive=True).get(key)
            if not isinstance(item, dict) or item.get("id") != rid or rid <= 0:
                raise MTNCloudError("Unexpected inventory detail during placement review")
            yield rid, item

    def review(self, project_ids: Sequence[int]) -> PlacementReview:
        policy = self._http.config.placement_policy
        if not policy or not project_ids:
            raise ValueError("Configure a placement policy and select projects")
        self._http.verify_tenant(policy.tenant_id)
        selected = set(unique_ids(project_ids))
        verified = set()
        seen_networks = set()
        observations = []

        def record(
            kind: str,
            rid: int,
            project: int | None,
            placement: Placement | None,
            reason: str | None = None,
            **extra: Any,
        ) -> None:
            if reason is None and project not in verified:
                reason = "project_not_verified"
            status = (
                "covered"
                if not reason
                else "unapproved"
                if reason == "outside_policy"
                else "unverified"
            )
            if placement:
                extra.update(
                    group_id=placement.group_id,
                    cloud_id=placement.cloud_id,
                    approval_id=placement.approval_id,
                    owner=placement.owner,
                    evidence_ref=placement.evidence_ref,
                )
            observations.append(
                PlacementObservation.model_validate(
                    {
                        "kind": kind,
                        "id": rid,
                        "project_id": project,
                        "status": status,
                        "reason": reason,
                        **extra,
                    }
                )
            )

        for pid in sorted(selected):
            pl = next((p for p in policy.placements if p.project_id == pid), None)
            if pl:
                try:
                    project = ProjectsResource(self._http).get(
                        pid, group=pl.group_id, cloud_id=pl.cloud_id
                    )
                    if project.code == f"pool-{pid}":
                        verified.add(pid)
                except (ValueError, MTNCloudError):
                    pass
            record("project", pid, pid, pl, None if pl else "project_not_in_policy")

        pinned = {i for p in policy.placements if p.project_id in selected for i in p.network_ids}
        for nid, net in self._details("/networks", "network"):
            project_id = (net.get("zonePool") or {}).get("id")
            if project_id and project_id not in selected and nid not in pinned:
                continue
            seen_networks.add(nid)
            try:
                record("network", nid, project_id, policy.network(net))
            except ForbiddenError:
                record("network", nid, project_id, None, "outside_policy")
            except (KeyError, TypeError, ValueError):
                record("network", nid, project_id, None, "missing_scope")

        for iid, raw in self._details("/instances", "instance"):
            vm = Instance.model_validate(raw)
            if vm.project_id and vm.project_id not in selected:
                continue
            try:
                ids = network_ids(vm)
                placement = policy.instance(self._http, raw)
                record(
                    "instance",
                    iid,
                    vm.project_id,
                    placement,
                    None if seen_networks.issuperset(ids) else "missing_network",
                    network_ids=sorted(ids),
                )
            except ForbiddenError:
                record("instance", iid, vm.project_id, None, "outside_policy")
            except (KeyError, TypeError, ValueError, MTNCloudError):
                record("instance", iid, vm.project_id, None, "incomplete_scope_or_interfaces")

        for bid, bucket in self._details("/storage-buckets", "storageBucket"):
            try:
                placement = policy.storage(bucket)
            except (ValueError, KeyError, TypeError, ForbiddenError):
                record("storage_bucket", bid, None, None, "unmapped_storage_origin")
                continue
            if placement.project_id in selected:
                record(
                    "storage_bucket",
                    bid,
                    placement.project_id,
                    placement,
                    storage_origin=https_origin(bucket["config"]["endpoint"]),
                )
        policy.check(self._http.config.url)
        return PlacementReview(
            policy_sha256=policy.sha256,
            project_ids=sorted(selected),
            tenant_id=policy.tenant_id,
            expires_at=policy.expires_at,
            observations=observations,
        )
