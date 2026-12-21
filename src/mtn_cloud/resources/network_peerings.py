"""Router peering through the MTN catalog workflow."""

from __future__ import annotations

import re
import threading
from collections.abc import Iterator
from typing import Any, Literal

from mtn_cloud.exceptions import MTNCloudError, NotFoundError
from mtn_cloud.http import HTTPClient
from mtn_cloud.models.network_services import NetworkPeering
from mtn_cloud.resources.base import wait_for
from mtn_cloud.resources.networks import NetworksResource
from mtn_cloud.resources.routers import RoutersResource

# Orders for different groups can still recalculate routes for a shared router.
_order_lock = threading.Lock()


def _batches(
    name: str,
    before: set[int],
    after: set[int],
    hub: int | None,
) -> Iterator[tuple[dict[str, Any], set[int]]]:
    """Keep membership within 2–29 during updates, with up to 20 IDs per order."""
    if not after:
        yield {"pcxAction": "delete", "pcxGroup": name}, set()
        return
    added = sorted(after - before)
    removed = sorted(before - after)
    if not before and hub is not None:
        added.remove(hub)
        added.insert(0, hub)
    free = max(0, len(before) + len(added) - 29)
    if free and len(before) - free < 2:
        raise ValueError("Change membership in stages to keep 2 to 29 routers throughout.")
    members = before.copy()
    for action, ids in (("remove", removed[:free]), ("add", added), ("remove", removed[free:])):
        for start in range(0, len(ids), 20):
            batch = ids[start : start + 20]
            config: dict[str, Any] = {"pcxRouters": batch}
            if not members:
                config.update(pcxAction="create", pcxNewGroup=name, pcxDesign="mesh")
                if hub is not None:
                    config.update(pcxDesign="hub", pcxHub=str(hub))
            else:
                config.update(pcxAction=action, pcxGroup=name)
            if action == "add":
                members.update(batch)
            else:
                members.difference_update(batch)
            yield config, members.copy()


class NetworkPeeringsResource:
    """Inspect and reconcile groups using network labels and router interfaces."""

    def __init__(self, http: HTTPClient) -> None:
        self._http = http

    def _membership(self, name: str) -> NetworkPeering:
        if not re.fullmatch(r"[a-z](?:[a-z0-9-]{0,18}[a-z0-9])?", name):
            raise ValueError(
                "Use a 1–20 character lowercase peering name starting with a letter and ending in a letter or digit."
            )
        networks = {
            n.id for n in NetworksResource(self._http).iter_all() if f"pcx-group:{name}" in n.labels
        }
        routers = []
        if networks:
            for router in RoutersResource(self._http).iter_with_interfaces():
                if networks.intersection(router.internal_network_ids):
                    routers.append(router.id)
        return NetworkPeering(name=name, router_ids=sorted(routers), network_ids=sorted(networks))

    def get(self, name: str) -> NetworkPeering:
        """Read visible group membership without submitting any catalog order."""
        observed = self._membership(name)
        if not observed.network_ids:
            raise NotFoundError(resource_type="NetworkPeering", resource_id=name)
        return observed

    def wait(
        self,
        name: str,
        order_id: int,
        *,
        router_ids: list[int],
        timeout: float = 300,
    ) -> NetworkPeering:
        """Resume a known order and verify membership. For deletion use an empty list."""
        from mtn_cloud.resources.catalog import CatalogOrderResource

        if order_id <= 0:
            raise ValueError("Reconcile the order in Catalog Inventory before retrying.")
        CatalogOrderResource(self._http).wait(order_id, timeout=timeout)
        return wait_for(
            lambda: self._membership(name),
            lambda state: (
                set(state.router_ids) == set(router_ids)
                and bool(state.network_ids) == bool(router_ids)
            ),
            description=f"peering {name} after order {order_id}",
            timeout=timeout,
        )

    def _apply(
        self,
        current: NetworkPeering,
        desired: list[int],
        hub: int | None = None,
    ) -> NetworkPeering:
        from mtn_cloud.resources.catalog import CatalogOrderResource

        if desired and (
            not 2 <= len(desired) <= 29
            or any(type(i) is not int or i < 1 for i in desired)
            or len(set(desired)) != len(desired)
        ):
            raise ValueError("Use 2 to 29 distinct positive router IDs.")
        if hub is not None and (type(hub) is not int or hub not in desired):
            raise ValueError("Include the hub router in router_ids.")
        orders = CatalogOrderResource(self._http)
        name = current.name
        with _order_lock:
            for config, expected in _batches(name, set(current.router_ids), set(desired), hub):
                if self._membership(name) != current:
                    raise MTNCloudError(
                        f"Peering {name!r} changed. Refresh membership before continuing."
                    )
                order_id = orders._submit_workflow("pcx-peer", config)
                try:
                    current = self.wait(name, order_id, router_ids=sorted(expected))
                except MTNCloudError as error:
                    error.response = {
                        "order_id": order_id,
                        "name": name,
                        "router_ids": sorted(expected),
                    }
                    raise
        return current

    def create(
        self,
        name: str,
        *,
        router_ids: list[int],
        hub_router_id: int | None = None,
        design: Literal["full_mesh", "hub_and_spoke"] | None = None,
    ) -> NetworkPeering:
        """Order a full mesh or supply a hub_router_id for hub and spoke."""
        inferred = "full_mesh" if hub_router_id is None else "hub_and_spoke"
        if design is not None and design != inferred:
            raise ValueError("Supply hub_router_id exactly when design is hub_and_spoke.")
        if not router_ids:
            raise ValueError("At least two routers are required.")
        return self._apply(
            NetworkPeering(name=name, router_ids=[], network_ids=[]), router_ids, hub_router_id
        )

    def update(self, name: str, *, router_ids: list[int]) -> NetworkPeering:
        """Reconcile membership without changing the topology. Retain an existing hub."""
        if not router_ids:
            raise ValueError("Use delete to remove the group.")
        current = self.get(name)
        if not current.router_ids:
            raise MTNCloudError("Cannot verify existing router membership.")
        return self._apply(current, router_ids)

    def delete(self, name: str) -> bool:
        """Order removal and wait for all labels to clear."""
        current = self._membership(name)
        if current.network_ids:
            self._apply(current, [])
        return True
