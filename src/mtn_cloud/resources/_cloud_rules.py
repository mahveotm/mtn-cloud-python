"""Manage firewall rules through the Security Groups catalog workflow."""

from __future__ import annotations

import re
import secrets
from ipaddress import ip_network
from typing import Any, Literal

from mtn_cloud.exceptions import MTNCloudError
from mtn_cloud.http import HTTPClient
from mtn_cloud.models.security_group import CloudRule, SecurityGroup
from mtn_cloud.resources._network_jobs import task_output

_UUID = re.compile(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}")
_ENTRY = re.compile(
    r"(ingress|egress) (IPv[46]) (TCP|UDP|ICMP|ICMPv6)(?: ([0-9-]+))? "
    r"(from|to) (.+) \(([^ ]+)(?: (.+))?\)"
)


def _inventory(output: str, name: str) -> dict[str, str]:
    """Reject incomplete inventory and ambiguous cloud rule prefixes."""
    header = f"Rules of '{name}' in the cloud: "
    expected = None
    result = {}
    for line in output.splitlines():
        if line.startswith(header):
            count = line[len(header) :]
            if expected is not None or not count.isdecimal():
                raise MTNCloudError("Ambiguous firewall inventory.")
            expected = int(count)
        elif expected is not None and line.startswith("  - "):
            match = re.fullmatch(r"  - \[([a-f0-9]{8})\] (.+)", line)
            if not match or match[1] in result:
                raise MTNCloudError("Ambiguous cloud rule IDs.")
            result[match[1]] = match[2]
    if len(result) != expected:
        raise MTNCloudError("Incomplete firewall inventory.")
    return result


def _validate(rule: CloudRule) -> None:
    if not re.fullmatch(r"[a-zA-Z0-9 ._/-]{0,200}", rule.name):
        raise ValueError("Use up to 200 letters, digits, spaces or ._/- in the rule name.")
    if not _UUID.fullmatch(rule.remote):
        network = ip_network(rule.remote)
        if str(network) != rule.remote or f"IPv{network.version}" != rule.ethertype:
            raise ValueError("Specify a canonical CIDR matching the IP family or a group UUID.")
    if rule.protocol == "icmp":
        if rule.destination_port_range is not None:
            raise ValueError("ICMP does not use a destination port.")
    else:
        ports = (rule.destination_port_range or "").split("-")
        if (
            len(ports) > 2
            or not all(
                re.fullmatch(r"[1-9][0-9]{0,4}", port) and int(port) <= 65535 for port in ports
            )
            or (len(ports) > 1 and int(ports[1]) <= int(ports[0]))
        ):
            raise ValueError("Use a destination port or ascending range within 1–65535.")


class CloudRules:
    def __init__(self, http: HTTPClient) -> None:
        self.http = http

    @staticmethod
    def location_ready(group: SecurityGroup) -> bool:
        return bool(
            group.verified_external_id
            and group.locations[0].zone_pool
            and group.locations[0].zone_pool.id > 0
        )

    def _form(self, group: SecurityGroup, action: str) -> dict[str, Any]:
        if not group.name or not self.location_ready(group):
            raise MTNCloudError(f"Security group {group.id} requires one verified cloud location.")
        loc = group.locations[0]
        assert loc.zone_pool is not None
        return {
            "sgrAction": action,
            "sgrProject": str(loc.zone_pool.id),
            "sgrGroup": loc.external_id,
        }

    def _groups(self, project: str) -> dict[str, str]:
        from mtn_cloud.resources.catalog import CatalogResource

        catalog = CatalogResource(self.http)
        item = catalog.get_by_code("sgr-rules")
        groups: dict[str, str] = {}
        for option in catalog.options(
            item.id, "sgrRemoteGroup1", form_values={"sgrProject": project}
        ):
            groups[option.name] = option.value if option.name not in groups else ""
        return groups

    def _order(self, group: SecurityGroup, form: dict[str, Any]) -> tuple[int, dict[str, str]]:
        from mtn_cloud.resources.catalog import CatalogOrderResource

        orders = CatalogOrderResource(self.http)
        order_id = orders._submit_workflow("sgr-rules", form)
        try:
            execution_id = orders.wait(order_id, timeout=300).execution_id
            result = task_output(self.http, execution_id or 0)
            return order_id, _inventory(result, group.name or "")
        except MTNCloudError as error:
            error.response = {"order_id": order_id, "security_group_id": group.id}
            raise

    def _match(
        self,
        group: SecurityGroup,
        rule_id: str,
        tag: str,
        rules: dict[str, str],
        project: str,
        groups: dict[str, str] | None = None,
    ) -> CloudRule | None:
        matches = [(prefix, text) for prefix, text in rules.items() if tag in text]
        if not matches:
            return None
        prefix, text = matches[0]
        m = _ENTRY.fullmatch(text)
        if len(matches) > 1 or not m or m[7] != tag or (m[1] == "ingress") != (m[5] == "from"):
            raise MTNCloudError("Cloud rule ownership could not be confirmed.")
        remote = m[6]
        if remote.startswith("group "):
            groups = groups if groups is not None else self._groups(project)
            remote = groups.get(remote[6:], "")
            if not _UUID.fullmatch(remote):
                raise MTNCloudError("Cannot uniquely identify the remote project group.")
        protocol = m[3].lower()
        if protocol.startswith("icmp"):
            if (protocol == "icmpv6") != (m[2] == "IPv6"):
                raise MTNCloudError("Unexpected ICMP family.")
            protocol = "icmp"
        rule = CloudRule(
            id=rule_id,
            security_group_id=group.id,
            external_id=prefix,
            direction=m[1],
            ethertype=m[2],
            protocol=protocol,
            destination_port_range=m[4],
            name=m[8] or "",
            remote=remote,
        )
        _validate(rule)
        return rule

    def create(
        self,
        group: SecurityGroup,
        *,
        remote: str,
        protocol: Literal["tcp", "udp", "icmp"],
        direction: Literal["ingress", "egress"],
        destination_port_range: str | None,
        ethertype: Literal["IPv4", "IPv6"] | None,
        name: str,
    ) -> CloudRule:
        form = self._form(group, "add")
        if group.active is not True:
            raise ValueError("Activate the security group before ordering a cloud rule.")
        expected = CloudRule(
            id="",
            external_id="",
            security_group_id=group.id,
            remote=remote,
            protocol=protocol,
            direction=direction,
            destination_port_range=destination_port_range,
            ethertype=ethertype or ("IPv6" if ":" in remote else "IPv4"),
            name=name,
        )
        _validate(expected)
        nonce = secrets.token_hex(12)
        tag = f"tf-{group.id}-{nonce}"
        form.update(
            sgrDirection1=direction,
            sgrEthertype1=expected.ethertype.lower(),
            sgrProtocol1=protocol,
            sgrDescription1=f"{tag} {expected.name}".rstrip(),
            sgrMore1=False,
        )
        if protocol != "icmp":
            form["sgrPorts1"] = expected.destination_port_range
        elif expected.ethertype == "IPv6":
            form["sgrProtocol1"] = "ipv6-icmp"
        groups = None
        if _UUID.fullmatch(expected.remote):
            groups = self._groups(form["sgrProject"])
            if list(groups.values()).count(expected.remote) != 1:
                raise ValueError("Select one uniquely named remote group in this project.")
            form.update(sgrRemoteType1="group", sgrRemoteGroup1=expected.remote)
        else:
            form.update(sgrRemoteType1="cidr", sgrRemoteCidr1=expected.remote)
        try:
            order_id, inventory = self._order(group, form)
            expected.id = f"catalog-{order_id}-{nonce}"
            found = self._match(group, expected.id, tag, inventory, form["sgrProject"], groups)
            if found is None or found.model_copy(update={"external_id": ""}) != expected:
                raise MTNCloudError(
                    f"Catalog order {order_id} did not confirm the exact cloud rule."
                )
            return found
        except MTNCloudError as error:
            info = dict(error.response or {})
            if "order_id" in info:
                expected.id = f"catalog-{info['order_id']}-{nonce}"
            error.response = {**info, "rule_id": expected.id, "marker": tag}
            raise

    def lookup(self, group: SecurityGroup, rule_id: str) -> CloudRule | None:
        parts = re.fullmatch(r"catalog-[1-9][0-9]*-([a-f0-9]{24})", rule_id)
        if not parts:
            raise ValueError("Expected the catalog rule ID returned by create_cloud_rule.")
        form = self._form(group, "list")
        _, rules = self._order(group, form)
        return self._match(group, rule_id, f"tf-{group.id}-{parts[1]}", rules, form["sgrProject"])

    @staticmethod
    def refresh(group: SecurityGroup, rule: CloudRule) -> CloudRule:
        """Resolve a synchronized UUID conservatively. A console-only inventory proves no deletion."""
        full_id = bool(_UUID.fullmatch(rule.external_id))
        if not full_id and not re.fullmatch("[0-9a-f]{8}", rule.external_id):
            raise ValueError("Expected a cloud rule prefix or UUID.")
        matches = [
            row
            for row in group.rules
            if row.external_id
            and _UUID.fullmatch(row.external_id)
            and row.external_id.startswith(rule.external_id)
        ]
        if len(matches) != 1:
            return rule
        row = matches[0]
        if rule.direction == "ingress":
            kind, remote = row.source_type, row.source
        else:
            kind, remote = row.destination_type, row.destination
        service = row.destination_port_range or row.port_range
        protocol = (row.protocol or "").lower()
        if protocol == "icmpv6" and rule.ethertype == "IPv6":
            protocol = "icmp"
        group_remote = bool(_UUID.fullmatch(rule.remote))
        marker = f"tf-{group.id}-{rule.id.rsplit('-', 1)[-1]}"
        tagged = row.name == marker or (row.name or "").startswith(marker + " ")
        exact_cidr = (
            not group_remote
            and not row.name
            and remote == rule.remote
            and kind == "cidr"
            and row.direction == rule.direction
            and protocol == rule.protocol
            and service == rule.destination_port_range
        )
        if not (full_id or tagged or exact_cidr):
            return rule
        if (
            row.enabled is False
            or row.policy not in (None, "accept")
            or row.direction not in (None, rule.direction)
            or row.ethertype not in (None, "", rule.ethertype)
            or protocol not in ("", rule.protocol)
            or (rule.destination_port_range and service and service != rule.destination_port_range)
            or (kind and kind != ("group" if group_remote else "cidr"))
            or (remote and remote != rule.remote and (not group_remote or _UUID.fullmatch(remote)))
        ):
            raise MTNCloudError("Synchronized cloud rule settings differ from the saved receipt.")
        return rule.model_copy(update={"external_id": row.external_id})

    def delete(self, group: SecurityGroup, rule: CloudRule) -> bool:
        current = self.lookup(group, rule.id)
        if current is None or current != rule.model_copy(
            update={"external_id": rule.external_id[:8]}
        ):
            raise MTNCloudError("Cloud rule settings or identity changed. Refusing removal.")
        form = self._form(group, "remove")
        form["sgrRules"] = current.external_id
        order_id, remaining = self._order(group, form)
        if current.external_id in remaining:
            raise MTNCloudError(f"Catalog order {order_id} did not remove the cloud rule.")
        return True
