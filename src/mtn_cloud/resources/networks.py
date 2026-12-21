"""Resource manager for MTN Cloud networks."""

from __future__ import annotations

from ipaddress import ip_address, ip_network
from math import isfinite
from typing import Any, List

from mtn_cloud.exceptions import MTNCloudError, NotFoundError
from mtn_cloud.models.network import (
    Network,
    NetworkCreate,
    NetworkPool,
    NetworkPoolIp,
    NetworkTypeInfo,
    NetworkUpdate,
    ResourceReference,
    Subnet,
)
from mtn_cloud.placement import PlacementPolicy
from mtn_cloud.resources._defaults import merge_labels, scope_defaults
from mtn_cloud.resources._managed import positive_id
from mtn_cloud.resources._network_scope import project_filter
from mtn_cloud.resources.base import BaseResource, wait_for
from mtn_cloud.resources.projects import list_pools, resolve_cloud, resolve_group, select_pool

_REMOVING = {"pendingremoval", "pendingdelete", "removing", "deleting"}
_FAILED = {"failed", "error"}


def _timeout(seconds: float) -> float:
    if not isfinite(seconds) or seconds <= 0:
        raise ValueError("Use a finite positive timeout in seconds.")
    return seconds


class _SubnetsResource(BaseResource[Subnet]):
    _path = "/subnets"
    _model = Subnet
    _name = "subnet"
    _item_key = "subnet"
    _list_key = "subnets"


class NetworksResource(BaseResource[Network]):
    """
    Manage MTN Cloud networks.

    Example:
        # List networks
        networks = cloud.networks.list()

        # List networks for a specific cloud
        networks = cloud.networks.list(cloud_id=1)

        # Get network
        network = cloud.networks.get(123)
    """

    _path = "/networks"
    _model = Network
    _name = "network"
    _list_key = "networks"
    _item_key = "network"

    def list(
        self,
        max_results: int | None = None,
        offset: int = 0,
        sort: str | None = None,
        direction: str | None = None,
        phrase: str | None = None,
        name: str | None = None,
        cloud_id: int | None = None,
        **filters: Any,
    ) -> List[Network]:
        """
        List networks.

        Args:
            max_results: Maximum number of results
            offset: Pagination offset
            sort: Field to sort by
            direction: Sort direction ('asc' or 'desc')
            phrase: Search phrase
            name: Filter by name
            cloud_id: Filter by cloud/zone ID
            **filters: Additional filters

        Returns:
            List of networks
        """
        if name:
            filters["name"] = name
        if cloud_id:
            filters["zoneId"] = cloud_id

        return super().list(
            max_results=max_results,
            offset=offset,
            sort=sort,
            direction=direction,
            phrase=phrase,
            **filters,
        )

    def discover(
        self,
        *,
        group: str | int | None = None,
        resource_pool: str | int | None = None,
        cloud_id: int | None = None,
        name_regex: str | None = None,
    ) -> List[Network]:
        """Search all pages in the resolved client scope, sorted by name and ID."""
        scope = scope_defaults(
            self._http, group=group, cloud_id=cloud_id, resource_pool=resource_pool
        )
        site = resolve_group(self._http, scope.group) if scope.group is not None else None
        zone = scope.cloud_id
        project_id = None
        if scope.resource_pool is not None:
            if not site:
                raise ValueError("Specify a group to resolve resource_pool.")
            zone = resolve_cloud(site, zone)
            project_id = select_pool(list_pools(self._http, site.id, zone), scope.resource_pool).id
        elif site and zone is not None:
            resolve_cloud(site, zone)

        rows = []
        for network in self.iter_all(name_regex=name_regex):
            if (
                (site and network.group_id is None)
                or (zone and network.cloud_id is None)
                or (project_id and network.resource_pool_id is None)
            ):
                network = self.get(network.id)
            if site and (
                network.group_id != site.id or (network.site and network.site.id != site.id)
            ):
                continue
            if zone is not None and network.cloud_id != zone:
                continue
            if project_id is not None and network.resource_pool_id != project_id:
                continue
            rows.append(network)
        return sorted(rows, key=lambda n: (n.name or "", n.id))

    def get(self, network_id: int, *, timeout: float | None = None) -> Network:
        """
        Get a network by ID.

        Args:
            network_id: Network ID

        Returns:
            Network object

        Raises:
            NotFoundError: If network not found
        """
        if timeout is None:
            network = super().get(network_id)
        else:
            network = self._parse_item(
                self._http.get(f"{self._path}/{network_id}", timeout=_timeout(timeout))
            )
        if network.id != network_id:
            raise MTNCloudError(f"Expected network {network_id}, got {network.id}.")
        return network

    def get_by_name(
        self,
        name: str,
        cloud_id: int | None = None,
        *,
        project_id: int | None = None,
        include_details: bool = False,
    ) -> Network:
        """
        Get a network by name.

        Args:
            name: Network name
            cloud_id: Optional cloud ID to narrow search
            project_id: Require a matching zonePool ID.
            include_details: Verify detail identity and expand subnet references.

        Returns:
            Network object

        Raises:
            NotFoundError: If network not found
            ValueError: If multiple networks have the exact name in the selected cloud
        """
        cloud_id = scope_defaults(self._http, cloud_id=cloud_id).cloud_id
        if cloud_id is not None and (type(cloud_id) is not int or cloud_id <= 0):
            raise ValueError("cloud_id must be a positive integer.")
        if project_id is not None and (type(project_id) is not int or project_id <= 0):
            raise ValueError("project_id must be a positive integer.")
        if include_details:

            def matches(network: Network) -> bool:
                return (
                    network.name == name
                    and cloud_id in (None, network.cloud_id)
                    and project_id in (None, network.resource_pool_id)
                )

            def in_scope(network: Network) -> bool:
                if cloud_id and network.cloud_id and network.cloud_id != cloud_id:
                    return False
                if (
                    project_id
                    and network.resource_pool_id
                    and network.resource_pool_id != project_id
                ):
                    return False
                if (cloud_id and not network.cloud_id) or (
                    project_id and not network.resource_pool_id
                ):
                    network = self.get(network.id)
                    if (
                        network.name != name
                        or (cloud_id and not network.cloud_id)
                        or (project_id and not network.resource_pool_id)
                    ):
                        raise MTNCloudError(f"Cannot confirm network {network.id} scope.")
                return matches(network)

            selected = self._get_exact(name, cloud_id=cloud_id, scope=in_scope)
            result = self.get(selected.id)
            if not matches(result):
                raise MTNCloudError("Network identity or placement changed during lookup.")
            return result
        return self._get_exact(
            name,
            cloud_id=cloud_id,
            scope=lambda n: (
                (cloud_id is None or n.cloud_id in (None, cloud_id))
                and (
                    project_id is None or (n.zone_pool is not None and n.zone_pool.id == project_id)
                )
            ),
        )

    def list_by_cloud(self, cloud_id: int) -> List[Network]:
        """
        List all networks in a specific cloud.

        Args:
            cloud_id: Cloud/zone ID

        Returns:
            List of networks in the cloud
        """
        return self.list(cloud_id=cloud_id)

    def _labels(self, labels: List[str] | None, network_id: int | None = None) -> List[str] | None:
        if network_id is not None and labels is None:
            return None
        merged = merge_labels(self._http, labels)
        if any(label.strip().startswith("pcx-group:") for label in merged or []):
            raise ValueError("Labels starting with pcx-group: are managed by network peering.")
        if network_id is not None:
            current = self.get(network_id)
            if "labels" not in current.model_fields_set:
                raise MTNCloudError("Cannot verify peering labels before replacing network labels.")
            membership = [label for label in current.labels if label.startswith("pcx-group:")]
            return [*(merged or []), *membership]
        return merged

    def provision(
        self,
        name: str,
        *,
        group: str | int | None = None,
        cloud_id: int | None = None,
        resource_pool: str | int | None = None,
        type: str | None = None,
        labels: List[str] | None = None,
        description: str | None = None,
        cidr: str | None = None,
        gateway: str | None = None,
        dns_primary: str | None = None,
        dns_secondary: str | None = None,
        vlan_id: int | None = None,
        allow_static_override: bool | None = None,
        assign_public_ip: bool | None = None,
        active: bool | None = None,
        dhcp_server: bool | None = None,
        visibility: str | None = None,
        timeout: float = 600,
    ) -> Network:
        """Resolve names, submit once and wait for the private network's subnet ID."""
        _timeout(timeout)
        scope = scope_defaults(
            self._http, group=group, cloud_id=cloud_id, resource_pool=resource_pool
        )
        if scope.group is None:
            raise ValueError("Specify a group or configure a client default.")
        site = resolve_group(self._http, scope.group)
        zone = resolve_cloud(site, scope.cloud_id)
        pool_id = None
        if scope.resource_pool is not None:
            pool_id = select_pool(list_pools(self._http, site.id, zone), scope.resource_pool).id
        kind = self.get_type_by_name(type) if type is not None else None
        if kind and kind.is_openstack and pool_id is None:
            raise ValueError("OpenStack networks require a resource_pool.")
        created = self.create(
            name,
            cloud_id=zone,
            group_id=site.id,
            type_id=kind.id if kind else None,
            resource_pool_id=pool_id,
            labels=labels,
            description=description,
            cidr=cidr,
            gateway=gateway,
            dns_primary=dns_primary,
            dns_secondary=dns_secondary,
            vlan_id=vlan_id,
            allow_static_override=allow_static_override,
            assign_public_ip=assign_public_ip,
            active=active,
            dhcp_server=dhcp_server,
            visibility=visibility,
        )
        requires_subnet = bool(
            cidr and (created.type_code or (kind.code if kind else None)) == "openstackPrivate"
        )

        policy = getattr(getattr(self._http, "config", None), "placement_policy", None)

        def read() -> Network | None:
            try:
                return self.get(created.id)
            except NotFoundError:
                return None

        def ready(network: Network | None) -> bool:
            if network is None:
                return False
            if (network.status or "").lower() in _FAILED | _REMOVING:
                raise MTNCloudError(f"Network {network.id} entered {network.status}.")
            if (
                network.group_id not in (None, site.id)
                or network.cloud_id not in (None, zone)
                or (pool_id is not None and network.resource_pool_id not in (None, pool_id))
            ):
                raise MTNCloudError(f"Network {network.id} returned a different placement.")
            if requires_subnet and not network.subnet_ids:
                return False
            if isinstance(policy, PlacementPolicy):
                try:
                    policy.network(network.model_dump(by_alias=True))
                except (KeyError, TypeError, ValueError) as error:
                    raise MTNCloudError(
                        f"Network {network.id} has incomplete placement."
                    ) from error
            return True

        try:
            result = wait_for(
                read, ready, description=f"network {created.id}", timeout=timeout, interval=2
            )
        except MTNCloudError as error:
            error.response = {"network_id": created.id}
            raise
        assert result is not None
        return result

    def create(
        self,
        name: str,
        *,
        cloud_id: int,
        group_id: int,
        type_id: int | None = None,
        resource_pool_id: int | None = None,
        display_name: str | None = None,
        labels: List[str] | None = None,
        description: str | None = None,
        cidr: str | None = None,
        gateway: str | None = None,
        dns_primary: str | None = None,
        dns_secondary: str | None = None,
        vlan_id: int | None = None,
        switch_id: str | None = None,
        pool_id: int | None = None,
        allow_static_override: bool | None = None,
        assign_public_ip: bool | None = None,
        active: bool | None = None,
        dhcp_server: bool | None = None,
        network_domain_id: int | None = None,
        search_domains: str | None = None,
        network_proxy_id: int | None = None,
        appliance_url_proxy_bypass: bool | None = None,
        no_proxy: str | None = None,
        visibility: str | None = None,
        tenant_ids: List[int] | None = None,
        resource_permission_all: bool | None = None,
        resource_permission_site_ids: List[int] | None = None,
    ) -> Network:
        """
        Create a network using MTN OpenStack-compatible fields.

        OpenStack network types (e.g. ``openstackPrivate``) require both an
        OpenStack ``type_id`` from ``list_types(openstack_only=True)`` and a
        ``resource_pool_id`` (the numeric pool ID from ``get_resource_pool``).

        Notes:
            - Non-OpenStack provider-specific `config` variants are intentionally excluded.
            - Use integer IDs for cloud/group/type to keep payload typing uniform.
        """
        if (
            type_id is not None
            and (
                (cidr and ip_network(cidr, strict=False).version == 6)
                or (gateway and ip_address(gateway).version == 6)
            )
            and self.get_type(type_id).code == "openstackPrivate"
        ):
            raise ValueError(
                "An openstackPrivate primary subnet requires an IPv4 CIDR and gateway."
            )
        create_model = NetworkCreate(
            name=name,
            cloud_id=cloud_id,
            group_id=group_id,
            type_id=type_id,
            resource_pool_id=resource_pool_id,
            display_name=display_name,
            labels=self._labels(labels),
            description=description,
            cidr=cidr,
            gateway=gateway,
            dns_primary=dns_primary,
            dns_secondary=dns_secondary,
            vlan_id=vlan_id,
            switch_id=switch_id,
            pool_id=pool_id,
            allow_static_override=allow_static_override,
            assign_public_ip=assign_public_ip,
            active=active,
            dhcp_server=dhcp_server,
            network_domain_id=network_domain_id,
            search_domains=search_domains,
            network_proxy_id=network_proxy_id,
            appliance_url_proxy_bypass=appliance_url_proxy_bypass,
            no_proxy=no_proxy,
            visibility=visibility,
            tenant_ids=tenant_ids,
            resource_permission_all=resource_permission_all,
            resource_permission_site_ids=resource_permission_site_ids,
        )
        payload = create_model.to_api_payload()
        created = self._create(payload)
        if created.id <= 0:
            raise MTNCloudError(
                "Network creation returned no valid ID. Inspect inventory before retrying."
            )
        return created

    def update(
        self,
        network_id: int,
        *,
        name: str | None = None,
        timeout: float | None = None,
        display_name: str | None = None,
        labels: List[str] | None = None,
        description: str | None = None,
        cidr: str | None = None,
        gateway: str | None = None,
        dns_primary: str | None = None,
        dns_secondary: str | None = None,
        vlan_id: int | None = None,
        switch_id: str | None = None,
        pool_id: int | None = None,
        allow_static_override: bool | None = None,
        assign_public_ip: bool | None = None,
        active: bool | None = None,
        dhcp_server: bool | None = None,
        network_domain_id: int | None = None,
        search_domains: str | None = None,
        network_proxy_id: int | None = None,
        appliance_url_proxy_bypass: bool | None = None,
        no_proxy: str | None = None,
        visibility: str | None = None,
        tenant_ids: List[int] | None = None,
        resource_permission_all: bool | None = None,
        resource_permission_site_ids: List[int] | None = None,
    ) -> Network:
        """
        Update a network using MTN OpenStack-compatible fields.

        Notes:
            - Non-OpenStack provider-specific `config` variants are intentionally excluded.
        """
        update_model = NetworkUpdate(
            name=name,
            display_name=display_name,
            labels=self._labels(labels, network_id),
            description=description,
            cidr=cidr,
            gateway=gateway,
            dns_primary=dns_primary,
            dns_secondary=dns_secondary,
            vlan_id=vlan_id,
            switch_id=switch_id,
            pool_id=pool_id,
            allow_static_override=allow_static_override,
            assign_public_ip=assign_public_ip,
            active=active,
            dhcp_server=dhcp_server,
            network_domain_id=network_domain_id,
            search_domains=search_domains,
            network_proxy_id=network_proxy_id,
            appliance_url_proxy_bypass=appliance_url_proxy_bypass,
            no_proxy=no_proxy,
            visibility=visibility,
            tenant_ids=tenant_ids,
            resource_permission_all=resource_permission_all,
            resource_permission_site_ids=resource_permission_site_ids,
        )
        payload = update_model.to_api_payload()
        options = {} if timeout is None else {"timeout": _timeout(timeout)}
        response = self._http.put(f"{self._path}/{network_id}", json=payload, **options)
        if "network" not in response and "id" not in response:
            return self.get(network_id, timeout=timeout)
        result = self._parse_item(response)
        if result.id != network_id:
            raise MTNCloudError("Network update returned a different ID.")
        return result

    def delete(self, network_id: int, *, wait: bool = False, timeout: float = 600) -> bool:
        """Submit deletion or resume an in-progress removal and confirm absence by ID."""
        if not wait:
            return self._delete(network_id)
        _timeout(timeout)
        try:
            current = self.get(positive_id(network_id))
        except NotFoundError:
            return True
        if (current.status or "").lower() not in _REMOVING:
            try:
                self._delete(network_id)
            except NotFoundError:
                pass
        self._wait_for_removal(network_id, timeout, (current.status or "").lower() in _FAILED)
        return True

    def wait_until_deleted(self, network_id: int, *, timeout: float = 600) -> None:
        """Poll for a detail 404 without repeating the deletion."""
        self._wait_for_removal(positive_id(network_id), timeout, False)

    def _wait_for_removal(self, network_id: int, timeout: float, failed_before: bool) -> None:
        def removed() -> bool:
            nonlocal failed_before
            try:
                current = self.get(network_id)
            except NotFoundError:
                return True
            failed = (current.status or "").lower() in _FAILED
            if failed and not failed_before:
                raise MTNCloudError(f"Network {network_id} deletion failed.")
            failed_before = failed
            return False

        wait_for(
            removed,
            bool,
            timeout=timeout,
            description=f"deletion of network {network_id}",
            interval=2,
        )

    def list_subnets(self, network_id: int) -> List[Subnet]:
        """Read and verify the subnets belonging to one parent network."""
        return self.list_all_subnets(network_id=network_id)

    def list_all_subnets(
        self,
        *,
        network_id: int | None = None,
        project_id: int | None = None,
        resource_pool: str | int | None = None,
        use_default_project: bool = False,
        name: str | None = None,
    ) -> List[Subnet]:
        """List subnets, optionally matching an exact parent, project and name."""
        project_id, cloud_id = project_filter(
            self._http, project_id, resource_pool, use_default_project
        )
        if network_id is None:
            parsed = list(_SubnetsResource(self._http).iter_all())
        else:
            path = f"{self._path}/{network_id}/subnets"
            response = self._http.get(path)
            subnets = _SubnetsResource(self._http)
            parsed = subnets._parse_list(response)
            total = (response.get("meta") or {}).get("total")
            if isinstance(total, int) and len(parsed) < total:
                subnets._path = path
                parsed = list(subnets.iter_all())
            if any(subnet.network_id != network_id for subnet in parsed):
                raise MTNCloudError(
                    f"Subnet discovery for network {network_id} returned subnets without a matching parent network. Retry discovery after the network is ready; no subnets were selected."
                )
        if project_id is not None:
            parents = set()
            if any(not row.network_id for row in parsed):
                raise MTNCloudError("Cannot verify project for a subnet with no parent network.")
            for network in self.iter_all():
                if network_id is not None and network.id != network_id:
                    continue
                if not network.resource_pool_id or (cloud_id and not network.cloud_id):
                    network = self.get(network.id)
                if network.resource_pool_id == project_id and cloud_id in (None, network.cloud_id):
                    parents.add(network.id)
            parsed = [row for row in parsed if row.network_id in parents]
        return sorted(
            (row for row in parsed if name is None or row.name == name), key=lambda row: row.id
        )

    def get_subnet(self, subnet_id: int, *, network_id: int | None = None) -> Subnet:
        """Fetch a subnet by ID and optionally verify its parent network."""
        subnet = _SubnetsResource(self._http).get(subnet_id)
        if subnet.id != subnet_id or (network_id is not None and subnet.network_id != network_id):
            raise MTNCloudError("Subnet identity or parent network does not match the request.")
        return subnet

    def get_subnet_by_name(self, name: str, *, network_id: int | None = None) -> Subnet:
        """Require a unique exact name across all matching subnets."""
        if not name.strip():
            raise ValueError("Subnet name must not be empty.")
        matches = self.list_all_subnets(network_id=network_id, name=name)
        if not matches:
            raise NotFoundError(resource_type="Subnet", resource_id=name)
        if len(matches) != 1:
            raise ValueError(f"Subnet {name!r} is ambiguous. Select by ID.")
        return matches[0]

    def wait_for_subnet(
        self,
        network_id: int,
        *,
        cidr: str | None = None,
        timeout: float = 300,
        poll_interval: float = 2,
    ) -> Subnet:
        """Wait for one subnet under the network and reject ambiguous placement."""

        def read() -> List[Subnet]:
            try:
                network = self.get(network_id)
            except NotFoundError:
                return []
            if (network.status or "").lower() in {
                "failed",
                "error",
                "deleting",
                "removing",
                "removed",
            }:
                raise MTNCloudError(f"Network {network_id} entered {network.status}.")
            rows = []
            for row in network.subnets or []:
                if row.network_id not in (None, network_id):
                    raise MTNCloudError(f"Subnet {row.id} belongs to a different network.")
                if row.id > 0 and (cidr is None or row.cidr == cidr):
                    rows.append(
                        row.model_copy(update={"network": ResourceReference(id=network_id)})
                    )
            if len(rows) > 1:
                raise ValueError(f"Multiple subnets on network {network_id}. Select a CIDR.")
            return rows

        return wait_for(
            read,
            bool,
            description=f"subnet of network {network_id}",
            timeout=timeout,
            interval=poll_interval,
        )[0]

    def list_types(
        self,
        name: str | None = None,
        code: str | None = None,
        phrase: str | None = None,
        openstack_only: bool = False,
    ) -> List[NetworkTypeInfo]:
        """
        List network types.

        Args:
            name: Optional exact name filter
            code: Optional exact code filter
            phrase: Optional phrase filter
            openstack_only: Return only network types tagged for OpenStack
        """
        params: dict[str, Any] = {"max": 500}
        if name:
            params["name"] = name
        if code:
            params["code"] = code
        if phrase:
            params["phrase"] = phrase

        response = self._http.get("/network-types", params=params)
        types = [NetworkTypeInfo.model_validate(item) for item in response.get("networkTypes", [])]
        if openstack_only:
            return [network_type for network_type in types if network_type.is_openstack]
        return types

    def get_type_by_name(self, name: str) -> NetworkTypeInfo:
        """Resolve an unambiguous exact network type name or code."""
        if not name.strip():
            raise ValueError("Network type must not be empty.")
        matches = [kind for kind in self.list_types() if name in (kind.name, kind.code)]
        if not matches:
            raise NotFoundError(resource_type="NetworkType", resource_id=name)
        if len(matches) > 1:
            raise ValueError("Network type is ambiguous. Select a unique code.")
        return matches[0]

    def get_type(self, type_id: int) -> NetworkTypeInfo:
        """
        Get a network type by ID.

        Args:
            type_id: Network type ID
        """
        response = self._http.get(f"/network-types/{type_id}")
        item = response.get("networkType", response)
        return NetworkTypeInfo.model_validate(item)

    def list_pools(
        self,
        max_results: int | None = None,
        offset: int = 0,
        phrase: str | None = None,
    ) -> List[NetworkPool]:
        """
        List network IP pools.

        Pools are managed ranges of addresses used for static IP assignment.

        Args:
            max_results: Maximum number of results
            offset: Pagination offset
            phrase: Search phrase

        Returns:
            List of network pools
        """
        params: dict[str, Any] = {}
        if max_results is not None:
            params["max"] = max_results
        if offset:
            params["offset"] = offset
        if phrase:
            params["phrase"] = phrase

        response = self._http.get(f"{self._path}/pools", params=params or None)
        return [NetworkPool.model_validate(item) for item in response.get("networkPools", [])]

    def get_pool(self, pool_id: int) -> NetworkPool:
        """
        Get a network pool by ID (includes its IP ranges).

        Args:
            pool_id: Network pool ID

        Returns:
            Network pool
        """
        response = self._http.get(f"{self._path}/pools/{pool_id}")
        item = response.get("networkPool", response)
        return NetworkPool.model_validate(item)

    def list_pool_ips(
        self,
        pool_id: int,
        *,
        max_results: int | None = None,
        phrase: str | None = None,
        ip_address: str | None = None,
        hostname: str | None = None,
    ) -> List[NetworkPoolIp]:
        """
        List the individual IP addresses tracked within a pool.

        Args:
            pool_id: Network pool ID
            max_results: Maximum number of results
            phrase: Partial match on ipAddress or hostname
            ip_address: Exact match on IP address
            hostname: Exact match on hostname

        Returns:
            List of pool IP records
        """
        params: dict[str, Any] = {}
        if max_results is not None:
            params["max"] = max_results
        if phrase:
            params["phrase"] = phrase
        if ip_address:
            params["ipAddress"] = ip_address
        if hostname:
            params["hostname"] = hostname

        response = self._http.get(f"{self._path}/pools/{pool_id}/ips", params=params or None)
        return [NetworkPoolIp.model_validate(item) for item in response.get("networkPoolIps", [])]
