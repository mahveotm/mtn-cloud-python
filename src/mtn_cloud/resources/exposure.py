"""Read-only review of visible instance addresses, security groups and synchronized rules."""

from __future__ import annotations

import re
from collections.abc import Sequence
from ipaddress import IPv6Address, ip_address, ip_network
from typing import Any

from pydantic import TypeAdapter

from mtn_cloud.exceptions import MTNCloudError
from mtn_cloud.http import HTTPClient
from mtn_cloud.models.exposure import ExposureObservation, ExposurePermit, InstanceExposure
from mtn_cloud.resources.security_groups import SecurityGroupsResource

_UUID = re.compile("[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_PRIVATE = tuple(map(ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")))
_FLAG = TypeAdapter(bool)


def _flag(value: Any) -> bool | None:
    try:
        return _FLAG.validate_python(value)
    except ValueError:
        return None


def _id(value: Any) -> int | None:
    if isinstance(value, dict):
        value = value.get("id")
    return value if type(value) is int and value > 0 else None


def _rows(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list) and all(isinstance(row, dict) for row in value):
        return value
    return []


def _addresses(vm: dict[str, Any], report: InstanceExposure) -> None:
    def inspect(value: Any, public: bool = False) -> None:
        if value is None or value == "":
            return
        try:
            if not isinstance(value, str) or "%" in value:
                raise ValueError
            addr = ip_address(value)
            if isinstance(addr, IPv6Address) and addr.ipv4_mapped:
                addr = addr.ipv4_mapped
            if (
                addr.is_loopback
                or addr.is_link_local
                or addr.is_unspecified
                or addr.is_multicast
                or str(addr) == "255.255.255.255"
            ):
                raise ValueError
        except ValueError:
            report.unresolved.append("address_unverified")
            return
        if public or not any(addr in prefix for prefix in _PRIVATE):
            report.has_public_ip = True

    def inspect_cards(cards: list[dict[str, Any]], *, server: bool) -> set[int | None]:
        networks = {_id(card.get("network")) for card in cards}
        if (
            None in networks
            or len(networks) != len(cards)
            or len(cards) > 1
            and sum(_flag(card.get("primaryInterface")) is True for card in cards) != 1
        ):
            report.unresolved.append("interfaces_unverified")
        keys = ("ipAddress", "ipv6Address", "publicIpAddress", "publicIpv6Address")
        for card in cards:
            if server and (not all(k in card for k in keys) or not any(card.get(k) for k in keys)):
                report.unresolved.append("address_unverified")
            for key in keys:
                inspect(card.get(key), key.startswith("public"))
        return networks

    for key in ("connectionInfo", "interfaces"):
        if vm.get(key) and not _rows(vm[key]):
            report.unresolved.append("interfaces_unverified")
    inspect(vm.get("ipAddress"))
    inspect(vm.get("externalIp"))
    for connection in _rows(vm.get("connectionInfo")):
        inspect(connection.get("ip"))
    top = inspect_cards(_rows(vm.get("interfaces")), server=False)
    details = _rows(vm.get("containerDetails"))
    if len(details) != 1 or len(vm.get("containers") or []) > 1:
        report.unresolved.append("interfaces_unverified")
    for container in details:
        server = container.get("server") or {}
        inspect(container.get("internalIp"))
        inspect(server.get("internalIp"))
        inspect(server.get("externalIp"))
        actual = inspect_cards(_rows(server.get("interfaces")), server=True)
        if not actual or (top and actual != top):
            report.unresolved.append("interfaces_unverified")


def _permit(rule: dict[str, Any], synced: bool) -> ExposurePermit | str:
    """Classify a visible rule or give the reason its effect cannot be determined."""
    if rule.get("policy") != "accept":
        return "policy_unresolved"
    if any(rule.get(k) is not None for k in ("sourceGroup", "destinationGroup")) or "group" in (
        rule.get("sourceType"),
        rule.get("destinationType"),
    ):
        return "peer_group"
    if rule.get("ruleType") not in (None, "", "custom", "customRule"):
        return "rule_type"
    direction = rule.get("direction")
    if direction not in ("ingress", "egress"):
        return "unrecognized_permit"
    side = "source" if direction == "ingress" else "destination"
    remote, kind = rule.get(side), rule.get(side + "Type")
    protocol = str(rule.get("protocol")).lower()
    # MTN reports default egress with an instance destination and a literal prefix.
    if (
        synced
        and direction == "egress"
        and kind == "instance"
        and rule.get("sourceType") == "all"
        and protocol == "any"
        and remote in ("0.0.0.0/0", "::/0")
    ):
        kind = "cidr"
    if kind != "cidr" or not isinstance(remote, str):
        return "remote_unresolved"
    family = "ipv6" if ":" in remote else "ipv4"
    if rule.get("ethertype") and str(rule["ethertype"]).lower() != family:
        return "family_mismatch"
    ports = rule.get("destinationPortRange") or None
    if protocol == "all":
        protocol = "any"
    elif protocol in ("icmpv6", "ipv6-icmp"):
        if family != "ipv6":
            return "family_mismatch"
        protocol = "icmp"
    elif (
        protocol in ("tcp", "udp")
        and synced
        and rule.get("ruleType") == "custom"
        and rule.get("portRange")
    ):
        if ports and ports != rule["portRange"]:
            return "ambiguous_ports"
        ports = rule["portRange"]
    try:
        return ExposurePermit.model_validate({"protocol": protocol, "cidr": remote, "ports": ports})
    except ValueError:
        return "unrecognized_permit"


def _review_rules(
    report: InstanceExposure,
    group_id: int,
    rules: list[dict[str, Any]],
    approved: dict[str, list[ExposurePermit]],
) -> None:
    group = f"group:{group_id}"
    seen: set[int] = set()
    active = False
    for rule in sorted(rules, key=lambda row: _id(row) or 0):
        rule_id = _id(rule)
        if not rule_id or rule_id in seen:
            report.unresolved.append(f"{group}:invalid_rule_id")
            continue
        seen.add(rule_id)
        ref = f"{group}:rule:{rule_id}"
        result = ExposureObservation(group_id=group_id, rule_id=rule_id, result="unresolved")
        report.rules.append(result)
        synced = bool(_UUID.fullmatch(str(rule.get("externalId"))))
        enabled = _flag(rule.get("enabled"))
        if enabled is False:
            result.result = "disabled"
            if synced:
                report.unresolved.append(f"{ref}:status_unverified")
            continue
        active = True
        if enabled is None and rule.get("enabled") is not None:
            report.unresolved.append(f"{ref}:status_unverified")
        if not synced:
            report.unresolved.append(f"{ref}:sync_unverified")
        flow = _permit(rule, synced)
        if isinstance(flow, str):
            report.unresolved.append(f"{ref}:{flow}")
            continue
        result.direction = rule["direction"]
        result.cidr, result.protocol, result.ports = flow.cidr, flow.protocol, flow.ports
        if any(entry.covers(flow) for entry in approved[rule["direction"]]):
            result.result = "permitted"
        else:
            result.result = "unexpected"
            report.violations.append(f"{ref}:unexpected_permit")
    if not active:
        report.unresolved.append(f"{group}:rules_unverified")


class ExposureResource:
    """Review visible configuration without submitting any catalog workflows."""

    def __init__(self, http: HTTPClient) -> None:
        self._http = http

    def review(
        self,
        instance_id: int,
        *,
        project_id: int,
        tenant_id: int | None = None,
        forbid_public_ip: bool = False,
        permitted_ingress: Sequence[ExposurePermit | dict[str, str]] = (),
        permitted_egress: Sequence[ExposurePermit | dict[str, str]] = (),
    ) -> InstanceExposure:
        """Compare each visible rule with approvals and separately record evidence gaps."""
        ids = (
            (instance_id, project_id) if tenant_id is None else (instance_id, project_id, tenant_id)
        )
        if any(type(value) is not int or value <= 0 for value in ids):
            raise ValueError("Instance, tenant and project IDs must be positive.")
        approved = {
            "ingress": [ExposurePermit.model_validate(row) for row in permitted_ingress],
            "egress": [ExposurePermit.model_validate(row) for row in permitted_egress],
        }
        tenant = self._http.verify_tenant(tenant_id)
        path = f"/instances/{instance_id}"
        vm = self._http.get(path, sensitive=True).get("instance")
        if not isinstance(vm, dict):
            raise MTNCloudError("Missing instance detail.")
        cloud = _id(vm.get("cloud"))
        pool = str((vm.get("config") or {}).get("resourcePoolId")).removeprefix("pool-")
        if (
            _id(vm) != instance_id
            or pool != str(project_id)
            or not cloud
            or _id(vm.get("accountId")) != tenant
            or vm.get("tenant")
            and _id(vm["tenant"]) != tenant
        ):
            raise MTNCloudError("Cannot verify the selected instance, tenant, cloud and project.")
        if self._http.config.placement_policy:
            self._http.config.placement_policy.instance(self._http, vm)
        report = InstanceExposure(instance_id=instance_id, project_id=project_id, tenant_id=tenant)
        if str(vm.get("status")).lower() not in ("running", "warning", "stopped", "suspended"):
            report.unresolved.append("instance_unsettled")
        _addresses(vm, report)
        if report.has_public_ip and forbid_public_ip:
            report.violations.append("public_ip")

        try:
            membership = self._http.get(path + "/security-groups", sensitive=True)
        except MTNCloudError:
            membership = {}
        report.firewall_enabled = _flag(membership.get("firewallEnabled"))
        if report.firewall_enabled is None:
            report.unresolved.append("firewall_unverified")
        elif not report.firewall_enabled:
            report.unresolved.append("firewall_disabled")
            report.violations.append("firewall_disabled")
        groups = _rows(membership.get("securityGroups"))
        meta = membership.get("meta") or {}
        if (
            not groups
            or meta.get("offset", 0) != 0
            or any(meta.get(key, len(groups)) != len(groups) for key in ("size", "total"))
        ):
            report.unresolved.append("membership_unverified")
        try:
            (report.default_group_id,) = SecurityGroupsResource(self._http).resolve_ids(
                (), cloud_id=cloud, resource_pool_id=project_id, include_default=True
            )
        except (ValueError, MTNCloudError):
            report.unresolved.append("default_group_unverified")

        owners = {}
        for group in groups:
            group_id = _id(group)
            if not group_id or group_id in owners:
                report.unresolved.append("invalid_membership")
                continue
            owners[group_id] = _id(group.get("accountId"))
        report.group_ids = sorted(owners)
        if report.default_group_id and report.default_group_id not in owners:
            report.unresolved.append("missing_default_group")
        for gid in report.group_ids:
            self._review_group(report, gid, owners[gid], cloud, approved)
        report.unresolved = sorted(set(report.unresolved))
        return report

    def _review_group(
        self,
        report: InstanceExposure,
        gid: int,
        owner: int | None,
        cloud: int,
        approved: dict[str, list[ExposurePermit]],
    ) -> None:
        try:
            group = self._http.get(f"/security-groups/{gid}", sensitive=True).get("securityGroup")
        except MTNCloudError:
            group = None
        if not isinstance(group, dict) or _id(group) != gid:
            report.unresolved.append(f"group:{gid}:unreadable")
            return
        locations = _rows(group.get("locations"))
        location = locations[0] if len(locations) == 1 else {}
        if (
            not owner
            or _id(group.get("accountId")) != owner
            or gid != report.default_group_id
            and owner != report.tenant_id
            or _id(location.get("zonePool")) != report.project_id
            or _id(location.get("zone")) != cloud
            or group.get("zone")
            and _id(group["zone"]) != cloud
        ):
            report.unresolved.append(f"group:{gid}:scope_unverified")
            return
        external = location.get("externalId")
        if (
            location.get("status") != "available"
            or not _UUID.fullmatch(str(external))
            or group.get("externalId")
            and group["externalId"] != external
            or not _flag(group.get("active"))
            or group.get("enabled") is not None
            and not _flag(group["enabled"])
        ):
            report.unresolved.append(f"group:{gid}:status_unverified")
        _review_rules(report, gid, _rows(group.get("rules")), approved)
