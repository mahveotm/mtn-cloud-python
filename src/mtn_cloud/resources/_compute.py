"""Validation shared by explicit VM provisioning and in-place attachment changes."""

from __future__ import annotations

import re
import warnings
from typing import Any

from mtn_cloud.exceptions import ForbiddenError, MTNCloudError, ValidationError
from mtn_cloud.http import HTTPClient
from mtn_cloud.models.instance import Instance
from mtn_cloud.models.network import Network
from mtn_cloud.resources._managed import positive_id
from mtn_cloud.resources.networks import NetworksResource
from mtn_cloud.resources.routers import RoutersResource

GIB = 1 << 30


def network_ids(vm: Instance) -> list[int]:
    """Read primary first. Never guess which of several cards is primary."""
    if (
        not vm.interfaces
        or len(vm.interfaces) > 1
        and sum(bool(i.primary_interface) for i in vm.interfaces) != 1
    ):
        raise ValidationError("Cannot verify primary interface")
    ids = vm.network_ids
    if len(ids) != len(vm.interfaces):
        raise ValidationError("Incomplete VM network inventory")
    return ids


def check_networks(
    http: HTTPClient, ids: list[int], group: int | None, cloud: int | None, project: int | None
) -> None:
    if (
        not group
        or not cloud
        or not project
        or not ids
        or any(type(i) is not int or i <= 0 for i in ids)
        or len(set(ids)) != len(ids)
    ):
        raise ValidationError("Specify distinct positive network IDs and a verified project")
    for nid in ids:
        project_network(http, nid, group, cloud, project)


def project_network(
    http: HTTPClient, network_id: int, group_id: int, cloud_id: int, project_id: int
) -> Network:
    network = NetworksResource(http).get(network_id)
    if (
        network.id != network_id
        or network.cloud_id != cloud_id
        or not network.group
        or network.group.id != group_id
        or (network.site is not None and network.site.id != group_id)
        or not network.zone_pool
        or network.zone_pool.id != project_id
        or not network.active
        or (network.status or "").lower()
        in {"failed", "error", "removing", "removed", "deleted", "deleting", "pendingremoval"}
    ):
        raise ValueError("The selected network must be active in this group, cloud and project.")
    return network


def new_disk(name: str, size: int, *, root: bool = False) -> dict[str, Any]:
    if (
        not name.strip()
        or (not root and name.strip().lower() == "root")
        or type(size) is not int
        or size <= 0
    ):
        raise ValidationError("Each disk needs a distinct name and a positive whole GiB size")
    return {
        "name": name,
        "size": size,
        "id": -1,
        "rootVolume": root,
        "storageType": 11,
        "datastoreId": "auto",
    }


def agent_default(http: HTTPClient, network_id: int) -> bool:
    """Follow the connected primary network. A route is not installation evidence."""
    try:
        return any(
            network_id in router.internal_network_ids
            and router.external_network is not None
            and router.external_network.id > 0
            for router in RoutersResource(http).iter_with_interfaces()
        )
    except MTNCloudError:
        warnings.warn(
            "Router lookup failed. Requesting the agent by default. Set install_agent=False for an isolated VM.",
            UserWarning,
            stacklevel=3,
        )
        return True


def floating_pool(http: HTTPClient, name: str, network_id: int, **scope: Any) -> str:
    """Resolve an allocation pool, whose ID differs from a router's external network."""
    try:
        routes = list(RoutersResource(http).iter_with_interfaces())
    except ForbiddenError:
        pass
    else:
        if not any(
            network_id in r.internal_network_ids
            and r.external_network
            and (
                not r.external_network.name or r.external_network.name.casefold() == name.casefold()
            )
            for r in routes
        ):
            raise ValidationError(f"Network {network_id} has no route to {name!r}")
    options = http.get("/options/openStack/openstackFloatingIpOptions", params=scope)
    codes = {
        str(o["value"])
        for o in options.get("data", [])
        if str(o.get("name")).casefold() == name.casefold()
        and re.fullmatch(r"pool-[1-9][0-9]*", str(o.get("value")))
    }
    if len(codes) != 1:
        raise ValidationError(f"Expected a unique floating IP pool named {name!r}")
    return codes.pop()


def attachment_payload(
    http: HTTPClient,
    vm: Instance,
    server: dict[str, Any],
    networks: list[int],
    additions: dict[str, int],
    growth: dict[str, int],
) -> dict[str, Any]:
    """MTN replaces collections on resize. Copy every live ID, even unchanged disks."""
    if not vm.is_running or not vm.plan or not vm.plan.id or not (networks or additions or growth):
        raise ValidationError("Specify attachment changes for one running VM with a known plan")
    cards = server.get("interfaces") or []
    if (
        not cards
        or sum(c.get("primaryInterface") is True for c in cards) != 1
        or any(type(c.get("id")) is not int or c["id"] <= 0 for c in cards)
        or len({c["id"] for c in cards}) != len(cards)
    ):
        raise MTNCloudError("Incomplete or ambiguous server interfaces")
    ordered = sorted(cards, key=lambda c: not c.get("primaryInterface"))
    ids = [positive_id((c.get("network") or {}).get("id", 0)) for c in ordered]
    observed = network_ids(vm)
    if ids[0] != observed[0] or sorted(ids[1:]) != sorted(observed[1:]):
        raise MTNCloudError("VM and server interfaces disagree")
    check_networks(http, ids + networks, vm.group_id, vm.cloud_id, vm.project_id)
    payload: dict[str, Any] = {
        "instance": {"id": vm.id, "plan": {"id": vm.plan.id}},
        "deleteOriginalVolumes": False,
    }
    if networks:
        payload["networkInterfaces"] = [
            {"id": c["id"], "network": {"id": f"network-{nid}"}}
            for c, nid in zip(ordered, ids, strict=True)
        ] + [{"network": {"id": f"network-{nid}"}} for nid in networks]
    volumes = []
    seen: set[str] = set()
    seen_ids: set[int] = set()
    for volume in vm.volumes:
        disk: dict[str, Any] = {
            k: volume.get(k)
            for k in ("id", "name", "size", "rootVolume", "storageType", "datastoreId")
        }
        name = disk["name"]
        if (
            any(x is None for x in disk.values())
            or not name
            or name in seen
            or disk["id"] in seen_ids
            or disk["storageType"] != 11
            or disk["size"] <= 0
            or disk["id"] <= 0
            or type(disk["rootVolume"]) is not bool
        ):
            raise MTNCloudError("Cannot preserve incomplete or duplicate disks")
        seen.add(name)
        seen_ids.add(disk["id"])
        if name in growth:
            if disk["rootVolume"] or type(growth[name]) is not int or growth[name] <= disk["size"]:
                raise ValidationError("Only data disks can grow to a larger whole GiB size")
            disk["size"] = growth[name]
        volumes.append(disk)
    if (
        sum(v["rootVolume"] for v in volumes) != 1
        or seen.intersection(additions)
        or not seen.issuperset(growth)
    ):
        raise ValidationError("Check the root disk and data volume names before resizing")
    payload["volumes"] = volumes + [new_disk(k, v) for k, v in additions.items()]
    return payload
