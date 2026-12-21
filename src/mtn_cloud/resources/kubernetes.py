"""Kubernetes inventory, delivery checks and explicit single-attempt maintenance."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from threading import Lock
from typing import Any, List, Literal

from pydantic import SecretStr

from mtn_cloud.exceptions import MTNCloudError
from mtn_cloud.http import HTTPClient
from mtn_cloud.models.catalog import CatalogReceipt
from mtn_cloud.models.kubernetes import KubernetesCluster, KubernetesDelivery, KubernetesUpdate
from mtn_cloud.resources._compute import project_network
from mtn_cloud.resources.base import BaseResource, wait_for
from mtn_cloud.resources.catalog import CatalogOrderResource


class _Clusters(BaseResource[KubernetesCluster]):
    _path = "/clusters"
    _model = KubernetesCluster
    _name = "cluster"
    _list_key = "clusters"
    _item_key = "cluster"
    _sensitive = True


class _Updates(BaseResource[KubernetesUpdate]):
    _model = KubernetesUpdate
    _name = "cluster update"
    _list_key = "updateDefinitions"


def _worker_scaling(
    cluster: KubernetesCluster, before: dict[int, str], after: dict[int, str]
) -> bool:
    groups = cluster.autoscaler_groups or []
    if not cluster.autoscaler_enabled or len(groups) != 1 or len(before) == len(after):
        return False
    group = groups[0]
    workers = list(after.values()).count("kube-worker")
    if not (group.id > 0 and group.name and 0 < group.min_nodes <= workers <= group.max_nodes):
        return False
    small, large = sorted((before, after), key=len)
    return small.items() <= large.items() and all(
        large[i] == "kube-worker" for i in large.keys() - small.keys()
    )


class KubernetesResource:
    """Work with verified Kubernetes identities in a mixed cluster inventory."""

    def __init__(self, http: HTTPClient) -> None:
        self._http = http
        self._inventory = _Clusters(http)
        self._lock = Lock()
        self._busy: set[int] = set()

    def iter_all(
        self, page_size: int = 100, *, exact_name: str | None = None
    ) -> Iterator[KubernetesCluster]:
        """Filter after pagination so an unrelated cluster never hides a later page."""
        for cluster in self._inventory.iter_all(page_size=page_size):
            if cluster.is_kubernetes and (exact_name is None or cluster.name == exact_name):
                yield cluster

    def list(self, *, exact_name: str | None = None) -> List[KubernetesCluster]:
        """Return visible Kubernetes clusters in ID order."""
        return sorted(self.iter_all(exact_name=exact_name), key=lambda cluster: cluster.id)

    def get(self, cluster_id: int, *, include_updates: bool = False) -> KubernetesCluster:
        if type(cluster_id) is not int or cluster_id <= 0:
            raise ValueError("Expected a positive cluster ID.")
        cluster = self._inventory.get(cluster_id)
        if cluster.id != cluster_id or not (
            cluster.name and cluster.uuid and cluster.is_kubernetes
        ):
            raise MTNCloudError("Unable to verify Kubernetes cluster identity.")
        cluster.available_updates = (
            {item.id: item.version for item in self.updates(cluster_id)}
            if include_updates
            else None
        )
        return cluster

    def updates(self, cluster_id: int) -> List[KubernetesUpdate]:
        """Return the upgrades currently offered for this cluster."""
        if type(cluster_id) is not int or cluster_id <= 0:
            raise ValueError("Expected a positive cluster ID.")
        updates = _Updates(self._http)
        updates._path = f"/clusters/{cluster_id}/available-updates"
        return list(updates.iter_all())

    def kubeconfig(self, cluster_id: int, *, uuid: str) -> SecretStr:
        """Read secret access material over verified HTTPS after checking the pinned UUID."""
        self._http.require_verified_https()
        if self.get(cluster_id).uuid != uuid:
            raise ValueError("The cluster UUID changed.")
        data = self._http.get(f"/clusters/{cluster_id}/api-config", sensitive=True)
        access = data.get("serviceAccess")
        if not isinstance(access, str) or not access.strip("* \r\t\n"):
            raise MTNCloudError("Kubeconfig is unavailable or redacted.")
        return SecretStr(access)

    def verify(
        self,
        receipt: CatalogReceipt,
        *,
        execution_id: int,
        previous: KubernetesDelivery | None = None,
    ) -> KubernetesDelivery:
        """Verify a self-managed order and compare with an earlier set of server roles."""
        if receipt.product_code != "K8S" or not receipt.masters or receipt.workers is None:
            raise ValueError("Expected a self-managed Kubernetes order receipt.")
        item = CatalogOrderResource(self._http).inspect(receipt, execution_id=execution_id)
        if item.outcome != "complete" or not item.cluster_id:
            raise MTNCloudError("The execution does not establish a cluster link.")
        cluster = self.get(item.cluster_id)
        if (
            cluster.name != receipt.name
            or not cluster.uuid
            or cluster.status != "ok"
            or cluster.group_id != receipt.group_id
            or cluster.cloud_id != receipt.cloud_id
        ):
            raise MTNCloudError("Cluster identity, health or placement could not be confirmed.")
        if previous and (
            previous.order_id != receipt.id
            or previous.execution_id != execution_id
            or previous.uuid != cluster.uuid
            or previous.cluster_id != cluster.id
        ):
            raise MTNCloudError("Cluster or workflow identity changed.")
        project_network(
            self._http, receipt.network_id, receipt.group_id, receipt.cloud_id, receipt.project_id
        )
        roles = cluster.node_roles
        if (
            not roles
            or "kube-master" not in roles.values()
            or any(role not in {"kube-master", "kube-worker"} for role in roles.values())
        ):
            raise MTNCloudError("Unknown or missing Kubernetes server role.")
        for node in roles:
            server = self._http.get(f"/servers/{node}", sensitive=True).get("server") or {}
            cards = server.get("interfaces") or []
            project_id = str(server.get("resourcePoolId")).removeprefix("pool-")
            if (
                server.get("id") != node
                or server.get("zoneId") != receipt.cloud_id
                or server.get("siteId") != receipt.group_id
                or project_id != str(receipt.project_id)
                or len(cards) != 1
                or (cards[0].get("network") or {}).get("id") != receipt.network_id
            ):
                raise MTNCloudError(f"Unable to verify placement of server {node}.")

        status: Literal["running", "drifted", "scaled"] = "running"
        baseline = previous.initial_node_roles if previous else None
        if previous and baseline is None and previous.status == "running":
            baseline = previous.roles
        if list(roles.values()).count("kube-master") != receipt.masters:
            status = "drifted"
        elif baseline is not None:
            if roles != baseline:
                status = "scaled" if _worker_scaling(cluster, baseline, roles) else "drifted"
        elif list(roles.values()).count("kube-worker") != receipt.workers:
            status = "drifted"
        else:
            baseline = roles
        return KubernetesDelivery(
            order_id=receipt.id,
            execution_id=execution_id,
            cluster_id=cluster.id,
            uuid=cluster.uuid,
            roles=roles,
            initial_node_roles=baseline,
            status=status,
        )

    def upgrade(
        self,
        cluster_id: int,
        *,
        uuid: str,
        current_version: str,
        update_id: int,
        target_version: str,
        confirm: bool,
        timeout: float = 1800,
        poll_interval: float = 10,
    ) -> KubernetesCluster:
        """Submit an offered update at most once and wait for a healthy target version."""
        if confirm is not True:
            raise ValueError("Explicit confirmation is required for a Kubernetes upgrade.")
        if (
            not target_version
            or target_version == current_version
            or type(update_id) is not int
            or update_id <= 0
        ):
            raise ValueError("Select a different version and a positive update ID.")

        def prepare(cluster: KubernetesCluster) -> dict[str, Any]:
            if not any(
                u.id == update_id and u.version == target_version for u in self.updates(cluster_id)
            ):
                raise ValueError("The requested upgrade is not currently offered.")
            return {"updateDefinitionId": update_id}

        return self._change(
            cluster_id,
            uuid,
            current_version,
            "execute-update",
            prepare,
            lambda k: k.service_version == target_version,
            timeout,
            poll_interval,
        )

    def configure_autoscaler(
        self,
        cluster_id: int,
        *,
        uuid: str,
        current_version: str,
        group: str,
        min_nodes: int,
        max_nodes: int,
        confirm: bool,
        timeout: float = 1800,
        poll_interval: float = 10,
    ) -> KubernetesCluster:
        """Enable or update one autoscaler group and verify the resulting worker bounds."""
        if confirm is not True:
            raise ValueError("Explicit confirmation is required for autoscaler changes.")
        if (
            not group.strip()
            or type(min_nodes) is not int
            or type(max_nodes) is not int
            or not 1 <= min_nodes <= max_nodes
        ):
            raise ValueError("Specify a worker group and positive minimum <= maximum.")
        settings: dict[str, Any] = {"name": group, "minNodes": min_nodes, "maxNodes": max_nodes}

        def matches(cluster: KubernetesCluster) -> bool:
            groups = cluster.autoscaler_groups
            if groups is None or len(groups) > 1:
                raise MTNCloudError("Cannot verify a unique autoscaler group.")
            if not groups:
                return False
            current = groups[0]
            if (
                current.id <= 0
                or current.name != group
                or settings.setdefault("id", current.id) != current.id
            ):
                raise MTNCloudError("Autoscaler group identity changed.")
            return (
                cluster.service_version == current_version
                and cluster.autoscaler_enabled is True
                and current.min_nodes == min_nodes
                and current.max_nodes == max_nodes
            )

        def prepare(cluster: KubernetesCluster) -> dict[str, Any]:
            return {"cluster": {"autoScalerEnabled": True, "autoScalerGroups": [settings.copy()]}}

        return self._change(
            cluster_id,
            uuid,
            current_version,
            "configure-autoscaler",
            prepare,
            matches,
            timeout,
            poll_interval,
        )

    def _change(
        self,
        cluster_id: int,
        uuid: str,
        current_version: str,
        action: str,
        prepare: Callable[[KubernetesCluster], dict[str, Any]],
        matches: Callable[[KubernetesCluster], bool],
        timeout: float,
        poll_interval: float,
    ) -> KubernetesCluster:
        if not current_version or not all(
            math.isfinite(v) and v > 0 for v in (timeout, poll_interval)
        ):
            raise ValueError("Provide the current version and positive finite wait bounds.")

        def read() -> KubernetesCluster:
            cluster = self.get(cluster_id)
            if (
                cluster.uuid != uuid
                or not cluster.managed
                or cluster.status in {"failed", "error", "deleting", "removing", "removed"}
            ):
                raise MTNCloudError("Cannot verify the original managed cluster.")
            return cluster

        def ready(cluster: KubernetesCluster) -> bool:
            if cluster.status != "ok":
                return False
            if matches(cluster):
                return True
            if cluster.service_version != current_version:
                raise MTNCloudError("Unexpected Kubernetes version. Refresh before maintenance.")
            return False

        with self._lock:
            if cluster_id in self._busy:
                raise MTNCloudError("Another maintenance request is in progress on this cluster.")
            self._busy.add(cluster_id)
        try:
            cluster = read()
            if cluster.status != "ok":
                raise ValueError("Maintenance requires a healthy cluster.")
            if ready(cluster):
                return cluster
            payload = prepare(cluster)
            result = self._http.post(
                f"/clusters/{cluster_id}/{action}", json=payload, sensitive=True
            )
            if result.get("success") is not True:
                raise MTNCloudError(
                    "Maintenance unconfirmed. Inspect cluster activity before retrying."
                )
            return wait_for(
                read,
                ready,
                description=f"cluster {cluster_id} maintenance",
                timeout=timeout,
                interval=poll_interval,
            )
        finally:
            with self._lock:
                self._busy.remove(cluster_id)
