"""Load balancer editor, listener policies, backend membership and public IPs."""

from __future__ import annotations

import re
import secrets
from builtins import list as builtin_list
from ipaddress import IPv4Address, ip_address
from typing import Literal
from urllib.parse import urlsplit

from mtn_cloud.exceptions import MTNCloudError, NotFoundError
from mtn_cloud.http import HTTPClient
from mtn_cloud.models.load_balancer import (
    LoadBalancer,
    LoadBalancerHealthMonitor,
    LoadBalancerIPPool,
    LoadBalancerListener,
    LoadBalancerMember,
    LoadBalancerPolicy,
    LoadBalancerPool,
)
from mtn_cloud.resources._lb_editor import LoadBalancerEditor, select
from mtn_cloud.resources._managed import fields
from mtn_cloud.resources.base import wait_for
from mtn_cloud.resources.networks import NetworksResource
from mtn_cloud.resources.routers import RoutersResource

Algorithm = Literal["ROUND_ROBIN", "LEAST_CONNECTIONS", "SOURCE_IP"]
Protocol = Literal["HTTP", "HTTPS", "TCP", "UDP"]


def _port(port: int) -> int:
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Use a port from 1 to 65535.")
    return port


def _weight(weight: int) -> int:
    if type(weight) is not int or not 0 <= weight <= 256:
        raise ValueError("Use a member weight from 0 to 256.")
    return weight


def _algorithm(algorithm: Algorithm) -> str:
    if algorithm not in ("ROUND_ROBIN", "LEAST_CONNECTIONS", "SOURCE_IP"):
        raise ValueError("Unsupported load balancing algorithm.")
    return algorithm


def _selector(target: str) -> dict[str, str]:
    if re.fullmatch(r"instance:[1-9][0-9]*", target):
        return {"instanceId": target.split(":")[1]}
    if re.fullmatch(r"cluster:[1-9][0-9]*:[a-z][a-z0-9-]*", target):
        return {"clusterGroup": target}
    raise ValueError("Use an instance:ID or cluster:ID:ROLE target.")


def _members(lb: LoadBalancer, pool_id: str, target: str) -> list[LoadBalancerMember]:
    pool = select(lb.pools, pool_id)
    if not pool or pool.members is None:
        raise MTNCloudError("Cannot verify member inventory.")
    tag = "morpheus:group:" + target.removeprefix("instance:")
    members: list[LoadBalancerMember] = []
    seen: set[str] = set()
    for member in pool.members:
        if member.tags is None or member.id in seen:
            raise MTNCloudError("Incomplete or ambiguous member identity.")
        seen.add(member.id)
        if tag not in member.tags:
            continue
        if (
            not member.enabled
            or member.backup is not False
            or not member.port
            or member.weight is None
            or not member.address
            or member.provisioning_status != "ACTIVE"
            or members
            and (members[0].port != member.port or members[0].weight != member.weight)
        ):
            raise MTNCloudError("Cannot verify consistent active member group settings.")
        members.append(member)
    return members


class LoadBalancersResource:
    """Manage MTN network load balancers. Even discovery executes the public editor task."""

    def __init__(self, http: HTTPClient) -> None:
        self._http = http
        self._editor = LoadBalancerEditor(http)

    def list(self, network_id: int, *, name: str | None = None) -> builtin_list[LoadBalancer]:
        """Check the network inventory for completeness and read each snapshot."""
        rows = [self.get(network_id, i) for i in sorted(self._editor.inventory(network_id))]
        return [row for row in rows if name is None or row.name == name]

    def get(self, network_id: int, load_balancer_id: str) -> LoadBalancer:
        """Read current status, listeners, pools, health monitors and members."""
        return self._editor.read(network_id, load_balancer_id)

    def get_by_name(self, name: str, *, network_id: int) -> LoadBalancer:
        """Require one exact match on the selected network."""
        rows = self.list(network_id, name=name)
        if not rows:
            raise NotFoundError(resource_type="LoadBalancer", resource_id=name)
        if len(rows) > 1:
            raise ValueError(f"Load balancer {name!r} is ambiguous.")
        return rows[0]

    def create(self, name: str, *, network_id: int) -> LoadBalancer:
        """Create an empty load balancer in the network's only subnet."""
        networks = NetworksResource(self._http)
        subnets = networks.get(network_id).subnets
        if not subnets or len(subnets) != 1:
            raise ValueError("Automatic VIP placement requires exactly one subnet.")
        subnet = networks.get_subnet(subnets[0].id)
        if not subnet.external_id or subnet.network_id not in (None, network_id):
            raise MTNCloudError("Cannot verify the network's external subnet identity.")
        spec = {
            "name": name,
            "vipSubnetId": subnet.external_id,
            "listeners": [],
            "pools": [],
            "tags": [],
        }
        return self._editor.save(LoadBalancer, "loadbalancer", network_id, "", spec)

    def update(self, network_id: int, load_balancer_id: str, *, name: str) -> LoadBalancer:
        """Rename a load balancer without changing its network."""
        return self._editor.save(
            LoadBalancer,
            "loadbalancer",
            network_id,
            load_balancer_id,
            {"name": name},
            object_id=load_balancer_id,
        )

    def delete(self, network_id: int, load_balancer_id: str) -> bool:
        """Remove an empty load balancer and verify absence in network inventory."""
        return self._editor.remove("loadbalancer", network_id, load_balancer_id, load_balancer_id)

    def create_pool(
        self,
        network_id: int,
        load_balancer_id: str,
        *,
        name: str,
        protocol: Protocol,
        algorithm: Algorithm = "ROUND_ROBIN",
        enabled: bool = True,
    ) -> LoadBalancerPool:
        """Add an empty backend pool."""
        if protocol not in ("HTTP", "HTTPS", "TCP", "UDP"):
            raise ValueError("Unsupported pool protocol.")
        spec = {
            "name": name,
            "protocol": protocol,
            "algorithm": _algorithm(algorithm),
            "adminStateUp": enabled,
        }
        return self._editor.save(LoadBalancerPool, "pool", network_id, load_balancer_id, spec)

    def update_pool(
        self,
        network_id: int,
        load_balancer_id: str,
        pool_id: str,
        *,
        name: str | None = None,
        algorithm: Algorithm | None = None,
        enabled: bool | None = None,
    ) -> LoadBalancerPool:
        """Change pool settings, retaining the existing protocol."""
        spec = fields(
            name=name,
            algorithm=_algorithm(algorithm) if algorithm is not None else None,
            adminStateUp=enabled,
        )
        return self._editor.save(
            LoadBalancerPool, "pool", network_id, load_balancer_id, spec, object_id=pool_id
        )

    def delete_pool(self, network_id: int, load_balancer_id: str, pool_id: str) -> bool:
        """Remove a pool after verifying the members and monitor are absent."""
        return self._editor.remove("pool", network_id, load_balancer_id, pool_id)

    def create_listener(
        self,
        network_id: int,
        load_balancer_id: str,
        *,
        name: str,
        protocol: Protocol | Literal["TERMINATED_HTTPS"],
        port: int,
        default_pool_id: str,
        tls_certificate_ref: str | None = None,
        enabled: bool = True,
    ) -> LoadBalancerListener:
        """Forward traffic to a compatible pool. TLS termination needs a container reference."""
        if protocol not in ("HTTP", "HTTPS", "TERMINATED_HTTPS", "TCP", "UDP"):
            raise ValueError("Unsupported listener protocol.")
        if (protocol == "TERMINATED_HTTPS") != bool(tls_certificate_ref):
            raise ValueError("Provide a TLS container reference only for TERMINATED_HTTPS.")
        spec = fields(
            name=name,
            protocol=protocol,
            port=_port(port),
            defaultPoolId=default_pool_id,
            defaultTlsContainerRef=tls_certificate_ref,
            adminStateUp=enabled,
        )
        return self._editor.save(
            LoadBalancerListener, "listener", network_id, load_balancer_id, spec
        )

    def update_listener(
        self,
        network_id: int,
        load_balancer_id: str,
        listener_id: str,
        *,
        name: str | None = None,
        default_pool_id: str | None = None,
        tls_certificate_ref: str | None = None,
        enabled: bool | None = None,
    ) -> LoadBalancerListener:
        """Change a listener's settings without moving its port."""
        spec = fields(
            name=name,
            defaultPoolId=default_pool_id,
            defaultTlsContainerRef=tls_certificate_ref,
            adminStateUp=enabled,
        )
        return self._editor.save(
            LoadBalancerListener,
            "listener",
            network_id,
            load_balancer_id,
            spec,
            object_id=listener_id,
        )

    def delete_listener(self, network_id: int, load_balancer_id: str, listener_id: str) -> bool:
        """Remove an unused listener."""
        return self._editor.remove("listener", network_id, load_balancer_id, listener_id)

    def create_member(
        self,
        network_id: int,
        load_balancer_id: str,
        pool_id: str,
        *,
        name: str,
        address: str,
        port: int,
        weight: int = 1,
        enabled: bool = True,
    ) -> LoadBalancerMember:
        """Register a single IPv4 backend."""
        ip = IPv4Address(address)
        if ip.is_unspecified or ip.is_multicast or ip.is_loopback or ip.is_reserved:
            raise ValueError("Select a unicast backend IPv4 address.")
        spec = fields(
            name=name,
            address=str(ip),
            port=_port(port),
            weight=_weight(weight),
            adminStateUp=enabled,
        )
        return self._editor.save(
            LoadBalancerMember, "member", network_id, load_balancer_id, spec, pool_id=pool_id
        )

    def update_member(
        self,
        network_id: int,
        load_balancer_id: str,
        pool_id: str,
        member_id: str,
        *,
        name: str | None = None,
        weight: int | None = None,
        enabled: bool | None = None,
    ) -> LoadBalancerMember:
        """Adjust weight, enablement or name. Preserve the address and port."""
        spec = fields(
            name=name, weight=_weight(weight) if weight is not None else None, adminStateUp=enabled
        )
        return self._editor.save(
            LoadBalancerMember,
            "member",
            network_id,
            load_balancer_id,
            spec,
            pool_id=pool_id,
            object_id=member_id,
        )

    def delete_member(
        self, network_id: int, load_balancer_id: str, pool_id: str, member_id: str
    ) -> bool:
        """Deregister a single backend."""
        return self._editor.remove(
            "member", network_id, load_balancer_id, member_id, pool_id=pool_id
        )

    def create_health_monitor(
        self,
        network_id: int,
        load_balancer_id: str,
        pool_id: str,
        *,
        name: str,
        type: Literal["HTTP", "TCP", "PING", "UDP-CONNECT"],
        delay: int,
        timeout: int,
        max_retries: int,
        enabled: bool = True,
    ) -> LoadBalancerHealthMonitor:
        """Create a pool's only health monitor. Times are in seconds."""
        if type not in ("HTTP", "TCP", "PING", "UDP-CONNECT"):
            raise ValueError("Unknown health monitor type.")
        spec = fields(
            name=name,
            type=type,
            delay=delay,
            timeout=timeout,
            maxRetries=max_retries,
            adminStateUp=enabled,
        )
        return self._editor.save(
            LoadBalancerHealthMonitor,
            "monitor",
            network_id,
            load_balancer_id,
            spec,
            pool_id=pool_id,
        )

    def update_health_monitor(
        self,
        network_id: int,
        load_balancer_id: str,
        pool_id: str,
        monitor_id: str,
        *,
        name: str | None = None,
        delay: int | None = None,
        timeout: int | None = None,
        max_retries: int | None = None,
        enabled: bool | None = None,
    ) -> LoadBalancerHealthMonitor:
        """Adjust monitor timing or enablement after checking its ID."""
        spec = fields(
            name=name, delay=delay, timeout=timeout, maxRetries=max_retries, adminStateUp=enabled
        )
        return self._editor.save(
            LoadBalancerHealthMonitor,
            "monitor",
            network_id,
            load_balancer_id,
            spec,
            pool_id=pool_id,
            object_id=monitor_id,
        )

    def delete_health_monitor(
        self,
        network_id: int,
        load_balancer_id: str,
        pool_id: str,
        monitor_id: str,
    ) -> bool:
        """Remove only the monitor with the selected ID."""
        return self._editor.remove(
            "monitor", network_id, load_balancer_id, monitor_id, pool_id=pool_id
        )

    def create_l7_policy(
        self,
        network_id: int,
        load_balancer_id: str,
        listener_id: str,
        *,
        name: str,
        position: int,
        action: Literal["REDIRECT_TO_POOL", "REDIRECT_TO_URL", "REJECT"],
        host: str | None = None,
        path_prefix: str | None = None,
        redirect_pool_id: str | None = None,
        redirect_url: str | None = None,
    ) -> LoadBalancerPolicy:
        """Append a host or path policy to an HTTP or terminated HTTPS listener."""
        if action not in ("REDIRECT_TO_POOL", "REDIRECT_TO_URL", "REJECT") or (
            (action == "REDIRECT_TO_POOL") != bool(redirect_pool_id)
            or (action == "REDIRECT_TO_URL") != bool(redirect_url)
        ):
            raise ValueError("Supply only the destination required for this action.")
        if not (host or path_prefix) or (
            path_prefix is not None and not path_prefix.startswith("/")
        ):
            raise ValueError("Specify a host or a path prefix beginning with '/'.")
        if redirect_url:
            target = urlsplit(redirect_url)
            if (
                target.scheme not in ("http", "https")
                or not target.hostname
                or target.username is not None
            ):
                raise ValueError("Specify an absolute HTTP(S) URL without credentials.")
        rules = [
            {
                "type": kind,
                "compareType": compare,
                "value": value,
                "adminStateUp": True,
                "invert": False,
            }
            for kind, compare, value in (
                ("HOST_NAME", "EQUAL_TO", host),
                ("PATH", "STARTS_WITH", path_prefix),
            )
            if value
        ]
        spec = fields(
            name=name,
            action=action,
            position=position,
            adminStateUp=True,
            rules=rules,
            redirectPoolId=redirect_pool_id,
            redirectUrl=redirect_url,
        )
        return self._editor.save(
            LoadBalancerPolicy,
            "l7policy",
            network_id,
            load_balancer_id,
            spec,
            listener_id=listener_id,
        )

    def delete_l7_policy(
        self,
        network_id: int,
        load_balancer_id: str,
        listener_id: str,
        policy_id: str,
    ) -> bool:
        """Remove the policy only if it still has the last position."""
        return self._editor.remove(
            "l7policy", network_id, load_balancer_id, policy_id, listener_id=listener_id
        )

    def get_member_group(
        self,
        network_id: int,
        load_balancer_id: str,
        pool_id: str,
        *,
        target: str,
    ) -> builtin_list[LoadBalancerMember]:
        """Read the members tagged for an instance or cluster role."""
        _selector(target)
        return _members(self._editor.active(network_id, load_balancer_id), pool_id, target)

    def create_member_group(
        self,
        network_id: int,
        load_balancer_id: str,
        pool_id: str,
        *,
        target: str,
        port: int,
        weight: int = 1,
    ) -> builtin_list[LoadBalancerMember]:
        """Register all backends for an instance:ID or cluster:ID:ROLE."""
        spec = dict(port=_port(port), weight=_weight(weight), backup=False, **_selector(target))
        with self._editor.lock:
            if self.get_member_group(network_id, load_balancer_id, pool_id, target=target):
                raise ValueError("Backend group already exists in this pool.")
            self._editor.run(
                "member-add",
                network_id,
                requestId=secrets.token_hex(16),
                lbId=load_balancer_id,
                poolId=pool_id,
                spec=spec,
            )
            lb = wait_for(
                lambda: self.get(network_id, load_balancer_id),
                lambda lb: (
                    lb.provisioning_status == "ACTIVE"
                    and bool(rows := _members(lb, pool_id, target))
                    and rows[0].port == port
                    and rows[0].weight == weight
                ),
                description=f"member group {target}",
                timeout=720,
                interval=4,
            )
            return _members(lb, pool_id, target)

    def delete_member_group(
        self,
        network_id: int,
        load_balancer_id: str,
        pool_id: str,
        *,
        target: str,
        member_ids: builtin_list[str],
    ) -> bool:
        """Remove a group only if its observed member IDs still match."""
        with self._editor.lock:
            current = self.get_member_group(network_id, load_balancer_id, pool_id, target=target)
            if not current:
                return True
            if sorted(member_ids) != sorted(row.id for row in current):
                raise MTNCloudError(
                    "Group membership changed. Review the new members before deleting."
                )
            self._editor.run(
                "member-remove",
                network_id,
                lbId=load_balancer_id,
                poolId=pool_id,
                **_selector(target),
            )
            wait_for(
                lambda: self.get(network_id, load_balancer_id),
                lambda lb: lb.provisioning_status == "ACTIVE" and not _members(lb, pool_id, target),
                description=f"removal of member group {target}",
                timeout=720,
                interval=4,
            )
            return True

    def list_floating_ip_pools(self, network_id: int) -> builtin_list[LoadBalancerIPPool]:
        """List allocation pool IDs in the network editor."""
        result = self._editor.run("fip-options", network_id).get("result") or {}
        rows = result.get("floatingIpPools")
        if not isinstance(rows, list):
            raise MTNCloudError("No floating IP pool inventory.")
        pools = [LoadBalancerIPPool.model_validate(row) for row in rows]
        if len({pool.id for pool in pools}) != len(pools):
            raise MTNCloudError("Duplicate floating IP pool identifiers.")
        return pools

    def get_floating_ip(self, network_id: int, load_balancer_id: str) -> str | None:
        """Return None only when the editor confirms there is no public address."""
        row = self._editor.inventory(network_id).get(load_balancer_id)
        if not row or row.get("vip_floating_known") is not True:
            raise MTNCloudError("Cannot confirm the current public address.")
        address = row.get("vip_floating")
        return str(ip_address(address)) if address else None

    def attach_floating_ip(self, network_id: int, load_balancer_id: str, *, pool_id: str) -> str:
        """Allocate a new public address from a routed external network."""
        with self._editor.lock:
            if self.get_floating_ip(network_id, load_balancer_id):
                raise ValueError("A public address is already attached.")
            pools = self.list_floating_ip_pools(network_id)
            pool = next((p for p in pools if p.id == pool_id), None)
            if pool is None or sum(p.name == pool.name for p in pools) > 1:
                raise ValueError("Select an unambiguous floating IP pool.")
            linked = any(
                network_id in r.internal_network_ids
                and r.external_network
                and r.external_network.name == pool.name
                for r in RoutersResource(self._http).iter_with_interfaces()
            )
            if not linked:
                raise ValueError("No verified route between the selected network and pool.")
            reply = self._editor.run(
                "fip-attach", network_id, lbId=load_balancer_id, floatingIpPoolId=pool_id
            )
            ip = (reply.get("result") or {}).get("floatingip") or {}
            if (
                not ip.get("id")
                or ip.get("floating_network_id") != pool_id
                or not ip.get("floating_ip_address")
            ):
                raise MTNCloudError(
                    "Allocation identity unverified. Inspect the VIP before retrying."
                )
            address = str(ip_address(ip["floating_ip_address"]))
            self._wait_for_ip(network_id, load_balancer_id, None, address)
            return address

    def detach_floating_ip(
        self,
        network_id: int,
        load_balancer_id: str,
        *,
        expected_address: str,
    ) -> bool:
        """Release a public address only when it matches the recorded allocation."""
        with self._editor.lock:
            current = self.get_floating_ip(network_id, load_balancer_id)
            if not current:
                return True
            if current != expected_address:
                raise MTNCloudError("Public address changed. Refusing to release the new address.")
            self._editor.run("fip-detach", network_id, lbId=load_balancer_id, release=True)
            self._wait_for_ip(network_id, load_balancer_id, current, None)
            return True

    def _wait_for_ip(
        self, network_id: int, lb_id: str, previous: str | None, desired: str | None
    ) -> None:
        def matches(observed: str | None) -> bool:
            if observed not in (previous, desired):
                raise MTNCloudError("Unexpected public address. Verify the allocation in MTN.")
            return observed == desired

        wait_for(
            lambda: self.get_floating_ip(network_id, lb_id),
            matches,
            description=f"public address on {lb_id}",
            timeout=360,
            interval=4,
        )
