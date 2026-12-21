"""Resource manager for MTN Cloud routers."""

from __future__ import annotations

import time
from collections.abc import Iterator
from math import isfinite
from typing import Any

from mtn_cloud.exceptions import MTNCloudError, NotFoundError, TimeoutError
from mtn_cloud.models.router import ExternalNetwork, Router, RouterCreate
from mtn_cloud.resources._defaults import OMITTED, scope_defaults
from mtn_cloud.resources._network_scope import project_scope
from mtn_cloud.resources.base import BaseResource, wait_for
from mtn_cloud.resources.networks import NetworksResource


class RoutersResource(BaseResource[Router]):
    """Inspect routers and create/delete MTN neutronRouter resources."""

    _path = "/networks/routers"
    _model = Router
    _name = "router"
    _list_key = "networkRouters"
    _item_key = "networkRouter"

    def _type_id(self) -> int:
        matches: list[dict[str, Any]] = []
        offset = 0
        while True:
            response = self._http.get(
                "/network-router-types", params={"max": 100, "offset": offset}
            )
            page = response.get("networkRouterTypes", [])
            matches.extend(item for item in page if item.get("code") == "neutronRouter")
            if len(page) < 100:
                break
            offset += len(page)
        if len(matches) != 1:
            raise ValueError("Expected exactly one available MTN neutronRouter type.")
        type_id = int(matches[0]["id"])
        detail = self._http.get(f"/network-router-types/{type_id}")["networkRouterType"]
        if (
            detail.get("code") != "neutronRouter"
            or not detail.get("creatable")
            or detail.get("hasNetworkServer")
        ):
            raise ValueError("The MTN neutronRouter type is not available for creation.")
        return type_id

    def get_by_name(self, name: str) -> Router:
        """Return one exact router match across all pages."""
        return self._get_exact(name)

    def discover(
        self,
        *,
        group: str | int | None = None,
        resource_pool: str | int | None = None,
        cloud_id: int | None = None,
        name_regex: str | None = None,
    ) -> list[Router]:
        """Scope routers through internal network membership, excluding shared gateways."""
        scope = scope_defaults(
            self._http, group=group, cloud_id=cloud_id, resource_pool=resource_pool
        )
        if any(value is not None for value in (scope.group, scope.cloud_id, scope.resource_pool)):
            networks = NetworksResource(self._http).discover(
                group=scope.group,
                cloud_id=scope.cloud_id,
                resource_pool=scope.resource_pool,
            )
            network_ids = {network.id for network in networks}
            routers = [
                router
                for router in self.iter_with_interfaces(name_regex=name_regex)
                if network_ids.intersection(router.internal_network_ids)
            ]
        else:
            routers = list(self.iter_all(name_regex=name_regex))
        return sorted(routers, key=lambda r: (r.name or "", r.id))

    def list_external_networks(
        self,
        *,
        group: str | int = OMITTED,
        resource_pool: str | int = OMITTED,
        cloud_id: int | None = None,
    ) -> list[ExternalNetwork]:
        """List router gateways scoped to a group, cloud, and resource pool.

        group accepts a name or numeric ID; resource_pool accepts a name, code,
        or numeric ID. Infer the cloud only when the group has exactly one.
        Returned IDs are Morpheus option values, not OpenStack UUIDs. These
        networks may be unavailable through the ordinary networks endpoint.
        """
        project = project_scope(
            self._http,
            group=None if group is OMITTED else group,
            resource_pool=None if resource_pool is OMITTED else resource_pool,
            cloud_id=cloud_id,
        )
        response = self._http.get(
            "/options/openstackExternalNetworks",
            params={
                "router.zone.id": project.cloud_id,
                "router.site.id": project.group_id,
                "router.poolId": project.code,
                "routerType.id": self._type_id(),
            },
        )
        if response.get("success") is False:
            raise MTNCloudError("External-network discovery failed.", response=response)
        if not isinstance(response.get("data"), list):
            raise MTNCloudError("External-network response is missing its options list.")
        return [ExternalNetwork.model_validate(item) for item in response["data"]]

    def get_external_network(
        self,
        name: str,
        *,
        group: str | int = OMITTED,
        resource_pool: str | int = OMITTED,
        cloud_id: int | None = None,
    ) -> ExternalNetwork:
        """Resolve one exact gateway name; reject missing or ambiguous matches."""
        if not name.strip():
            raise ValueError("External network name must not be empty.")
        networks = self.list_external_networks(
            group=group, resource_pool=resource_pool, cloud_id=cloud_id
        )
        matches = [network for network in networks if network.name == name]
        if len(matches) > 1:
            raise ValueError(
                f"External network {name!r} is ambiguous; list the options and select an ID explicitly."
            )
        if not matches:
            available = ", ".join(network.name for network in networks)
            raise NotFoundError(
                resource_type="ExternalNetwork",
                resource_id=name,
                message=f"External network {name!r} is unavailable in the selected scope. Available names: {available}.",
            )
        return matches[0]

    def _submit(self, request: RouterCreate, *, pool_code: str | None = None) -> int:
        payload = request.to_api_payload(self._type_id(), pool_code=pool_code)
        response = self._http.post(self._path, json=payload)
        router_id = response.get("id")
        if response.get("success") is not True or type(router_id) is not int or router_id <= 0:
            raise MTNCloudError(
                "Router creation did not return success and a valid ID.",
                response=response,
            )
        return router_id

    def provision(
        self,
        name: str,
        *,
        internal_subnet_ids: list[int],
        group: str | int | None = None,
        cloud_id: int | None = None,
        resource_pool: str | int | None = None,
        external_network_id: int | None = None,
        enabled: bool = True,
        timeout: float = 300,
    ) -> Router:
        """Resolve project names or client defaults, submit once and wait for readiness."""
        self._deadline(timeout, 5)
        project = project_scope(
            self._http, group=group, cloud_id=cloud_id, resource_pool=resource_pool
        )
        request = RouterCreate(
            name=name,
            group_id=project.group_id,
            cloud_id=project.cloud_id,
            resource_pool_id=project.id,
            internal_subnet_ids=internal_subnet_ids,
            external_network_id=external_network_id,
            enabled=enabled,
        )
        router_id = self._submit(request, pool_code=project.code)
        try:
            return self.wait_until_ready(router_id, timeout=timeout)
        except MTNCloudError as error:
            error.response = {**(error.response or {}), "router_id": router_id}
            raise

    def create(
        self,
        name: str,
        *,
        group_id: int,
        cloud_id: int,
        resource_pool_id: int,
        internal_subnet_ids: list[int],
        external_network_id: int | None = None,
        enabled: bool = True,
    ) -> Router:
        """Submit an MTN router and fetch its initial state.

        Use numeric Morpheus IDs, including the resource pool's numeric ID.
        Internal subnets must belong to that pool. Call wait_until_ready() to
        confirm provisioning; successful submission alone does not mean ready.
        Errors after creation include the router ID in response["router_id"].
        """
        request = RouterCreate(
            name=name,
            group_id=group_id,
            cloud_id=cloud_id,
            resource_pool_id=resource_pool_id,
            internal_subnet_ids=internal_subnet_ids,
            external_network_id=external_network_id,
            enabled=enabled,
        )
        router_id = self._submit(request)
        try:
            return self._read(router_id)
        except Exception as exc:
            raise MTNCloudError(
                f"Router {router_id} was submitted but could not be read; inspect or delete it by ID.",
                response={"router_id": router_id},
            ) from exc

    def _read(self, resource_id: int) -> Router:
        """Read a router and confirm its identity."""
        router = self.get(resource_id)
        if router.id != resource_id:
            raise MTNCloudError("Router ID does not match the request.")
        return router

    def iter_with_interfaces(self, *, name_regex: str | None = None) -> Iterator[Router]:
        """Expand sparse rows before inferring network membership."""
        for router in self.iter_all(name_regex=name_regex):
            if "interfaces" not in router.model_fields_set:
                router = self._read(router.id)
            if "interfaces" not in router.model_fields_set:
                raise MTNCloudError(f"Missing interfaces for router {router.id}.")
            yield router

    def _subnet_ids(self, router: Router) -> list[int]:
        networks = NetworksResource(self._http)
        ids: list[int] = []
        if "interfaces" not in router.model_fields_set:
            raise MTNCloudError(f"Missing interface inventory for router {router.id}.")
        for iface in router.interfaces:
            if not iface.network:
                raise MTNCloudError(f"Missing interface network for router {router.id}.")
            if iface.network.id not in router.internal_network_ids:
                continue
            network = networks.get(iface.network.id)
            matches = [
                subnet.id
                for subnet in network.subnets or []
                if (not iface.cidr or subnet.cidr == iface.cidr)
                and subnet.network_id in (None, network.id)
                and subnet.id > 0
            ]
            if len(matches) != 1:
                raise MTNCloudError(
                    f"Cannot uniquely match the subnet of network {network.id} on router {router.id}."
                )
            ids.extend(matches)
        return ids

    def update(
        self,
        router_id: int,
        *,
        internal_subnet_ids: list[int] | None = None,
        external_network_id: int | None = None,
        detach_gateway: bool = False,
        enabled: bool | None = None,
        timeout: float = 300,
        poll_interval: float = 5,
    ) -> Router:
        """Replace selected settings, then verify the observed interfaces and gateway.

        Omitted fields are preserved. Set detach_gateway=True to clear the gateway.
        """
        self._deadline(timeout, poll_interval)
        if detach_gateway and external_network_id is not None:
            raise ValueError("A router cannot attach and detach a gateway in one update.")
        if external_network_id is not None and (
            type(external_network_id) is not int or external_network_id <= 0
        ):
            raise ValueError("Specify a positive external network ID.")
        if internal_subnet_ids is not None and (
            not internal_subnet_ids
            or any(type(i) is not int or i <= 0 for i in internal_subnet_ids)
        ):
            raise ValueError("Specify at least one positive internal subnet ID.")
        current = self._read(router_id)
        self._require_mtn(current)
        if enabled is None and "enabled" not in current.model_fields_set:
            raise MTNCloudError(f"Cannot determine whether router {router_id} is enabled.")
        desired_enabled = current.enabled if enabled is None else enabled
        gateway = current.external_network.id if current.external_network else None
        desired_gateway = None if detach_gateway else external_network_id or gateway
        desired_ids = (
            self._subnet_ids(current)
            if internal_subnet_ids is None
            else list(dict.fromkeys(internal_subnet_ids))
        )
        if not desired_ids:
            raise MTNCloudError("No existing internal subnets could be confirmed.")
        fields: dict[str, Any] = {
            "enabled": desired_enabled,
            "interfaces": {"networkSubnet": {"id": desired_ids}},
        }
        if desired_gateway != gateway:
            fields["externalNetwork"] = {"id": desired_gateway} if desired_gateway else None
        self._http.put(f"{self._path}/{router_id}", json={"networkRouter": fields})

        def matches(router: Router) -> bool:
            self._require_mtn(router)
            status = (router.status or "").lower()
            if status in {"error", "failed"}:
                raise MTNCloudError(f"Router {router_id} update failed.")
            return (
                status in {"ok", "active", "available"}
                and "enabled" in router.model_fields_set
                and router.enabled == desired_enabled
                and (router.external_network.id if router.external_network else None)
                == desired_gateway
                and sorted(self._subnet_ids(router)) == sorted(desired_ids)
            )

        return wait_for(
            lambda: self._read(router_id),
            matches,
            description=f"router {router_id} settings",
            timeout=timeout,
            interval=poll_interval,
        )

    def delete(self, router_id: int) -> bool:
        """Submit deletion of an MTN router; an already absent router is success.

        Call wait_until_deleted() to confirm removal. Other router types cannot
        be deleted through this manager.
        """
        try:
            router = self._read(router_id)
        except NotFoundError:
            return True
        self._require_mtn(router)
        networks = NetworksResource(self._http)
        for network_id in router.internal_network_ids:
            if any(label.startswith("pcx-group:") for label in networks.get(network_id).labels):
                raise ValueError(f"Remove router {router_id} from network peering before deletion.")
        try:
            return self._delete(router_id)
        except NotFoundError:
            return True

    @staticmethod
    def _require_mtn(router: Router) -> None:
        if router.type is None or router.type.code != "neutronRouter":
            raise ValueError(f"Router {router.id} is not an MTN neutronRouter.")

    @staticmethod
    def _deadline(timeout: float, poll_interval: float) -> float:
        if not all(isfinite(v) and v > 0 for v in (timeout, poll_interval)):
            raise ValueError("timeout and poll_interval must be positive.")
        return time.monotonic() + timeout

    def wait_until_ready(
        self, router_id: int, timeout: float = 300, poll_interval: float = 5
    ) -> Router:
        """Wait for ok/available/active; raise on provisioning failure or timeout."""
        deadline = self._deadline(timeout, poll_interval)
        while True:
            try:
                router = self._read(router_id)
            except NotFoundError:
                status = "awaiting inventory"
            else:
                self._require_mtn(router)
                status = (router.status or "").lower()
                if status in {"ok", "available", "active"}:
                    return router
            if status in {"failed", "error"}:
                raise MTNCloudError(
                    f"Router {router_id} provisioning failed: {status}.",
                    response={"router_id": router_id, "status": status},
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    f"Router {router_id} did not become ready (status: {status}).",
                    timeout=timeout,
                    response={"router_id": router_id, "status": status},
                )
            time.sleep(min(poll_interval, remaining))

    def wait_until_deleted(
        self, router_id: int, timeout: float = 300, poll_interval: float = 5
    ) -> bool:
        """Wait until the router endpoint returns 404; other API errors propagate."""
        deadline = self._deadline(timeout, poll_interval)
        while True:
            try:
                self._read(router_id)
            except NotFoundError:
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    f"Router {router_id} was not deleted.",
                    timeout=timeout,
                    response={"router_id": router_id},
                )
            time.sleep(min(poll_interval, remaining))
