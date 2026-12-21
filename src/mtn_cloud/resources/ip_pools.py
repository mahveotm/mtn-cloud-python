"""Morpheus-managed IPv4 pools."""

from __future__ import annotations

from mtn_cloud.models.network import NetworkPool
from mtn_cloud.models.network_services import IPPoolSettings, IPRange
from mtn_cloud.resources._managed import ManagedResource, positive_id


class IPPoolsResource(ManagedResource[NetworkPool]):
    """Manage contiguous address ranges and DNS settings for an IPv4 pool."""

    _path = "/networks/pools"
    _model = NetworkPool
    _name = "IP pool"
    _list_key = "networkPools"
    _item_key = "networkPool"

    def create(
        self,
        name: str,
        *,
        ip_ranges: list[IPRange],
        gateway: str | None = None,
        netmask: str | None = None,
        dns_domain: str | None = None,
        dns_servers: list[str] | None = None,
    ) -> NetworkPool:
        """Create a pool with one or more non-overlapping, inclusive ranges."""
        settings = IPPoolSettings(
            name=name,
            ip_ranges=ip_ranges,
            gateway=gateway,
            netmask=netmask,
            dns_domain=dns_domain,
            dns_servers=dns_servers,
        )
        return self._create(settings.to_api_payload())

    def update(
        self,
        pool_id: int,
        *,
        name: str,
        ip_ranges: list[IPRange],
        gateway: str | None = None,
        netmask: str | None = None,
        dns_domain: str | None = None,
        dns_servers: list[str] | None = None,
    ) -> NetworkPool:
        """Submit a complete replacement range list for a pool."""
        settings = IPPoolSettings(
            name=name,
            ip_ranges=ip_ranges,
            gateway=gateway,
            netmask=netmask,
            dns_domain=dns_domain,
            dns_servers=dns_servers,
        )
        return self._check_id(
            self._update(positive_id(pool_id), settings.to_api_payload()), pool_id
        )
