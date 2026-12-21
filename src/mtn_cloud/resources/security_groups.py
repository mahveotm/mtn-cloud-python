"""Resource manager for MTN Cloud security groups."""

from __future__ import annotations

import warnings
from collections.abc import Sequence
from typing import Any, List, Literal

from mtn_cloud.exceptions import MTNCloudError, NotFoundError
from mtn_cloud.models.security_group import (
    CloudRule,
    SecurityGroup,
    SecurityGroupCreate,
    SecurityGroupRule,
    SecurityGroupRuleCreate,
    SecurityGroupRuleUpdate,
    SecurityGroupUpdate,
)
from mtn_cloud.resources._cloud_rules import CloudRules
from mtn_cloud.resources._defaults import scope_defaults
from mtn_cloud.resources._network_scope import project_filter, project_scope
from mtn_cloud.resources.base import BaseResource, wait_for


class SecurityGroupsResource(BaseResource[SecurityGroup]):
    """
    Manage security groups and their firewall rules.

    Security groups are the firewall layer for MTN Cloud instances. You must
    create and configure a security group in the console (or via this SDK)
    before attaching it to an instance during provisioning.

    Example:
        # Create a security group
        sg = cloud.security_groups.create(
            name="web-servers",
            description="HTTP, HTTPS, and SSH access",
        )

        # Add rules
        cloud.security_groups.create_rule(
            sg.id,
            name="allow-ssh",
            direction="ingress",
            protocol="tcp",
            destination_port_range="22",
        )
        cloud.security_groups.create_rule(
            sg.id,
            name="allow-https",
            direction="ingress",
            protocol="tcp",
            destination_port_range="443",
        )

        # List all security groups
        for sg in cloud.security_groups.list():
            print(f"{sg.name} ({len(sg.rules)} rules)")
    """

    _path = "/security-groups"
    _model = SecurityGroup
    _name = "security group"
    _list_key = "securityGroups"
    _item_key = "securityGroup"

    def list(
        self,
        max_results: int | None = None,
        offset: int = 0,
        sort: str | None = None,
        direction: str | None = None,
        phrase: str | None = None,
        name: str | None = None,
        **filters: Any,
    ) -> list[SecurityGroup]:
        """
        List security groups.

        Args:
            max_results: Maximum number of results
            offset: Pagination offset
            phrase: Search phrase
            name: Filter by name
            **filters: Additional filters

        Returns:
            List of security groups
        """
        if name:
            filters["name"] = name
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
        name: str | None = None,
        resource_pool_id: int | None = None,
        resource_pool: str | int | None = None,
        use_default_project: bool = False,
    ) -> List[SecurityGroup]:
        """List exact matches, exposing a UUID and status for a single matching location."""
        pool_id, cloud_id = project_filter(
            self._http, resource_pool_id, resource_pool, use_default_project
        )
        rows = []
        for group in self.iter_all(exact_name=name):
            locations = [
                loc
                for loc in group.locations
                if (pool_id is None or (loc.zone_pool and loc.zone_pool.id == pool_id))
                and (cloud_id is None or (loc.zone and loc.zone.id == cloud_id))
            ]
            if pool_id is not None and not locations:
                continue
            external_id = locations[0].external_id if len(locations) == 1 else None
            rows.append(
                group.model_copy(update={"locations": locations, "external_id": external_id})
            )
        return sorted(rows, key=lambda g: g.id)

    def get(self, security_group_id: int) -> SecurityGroup:
        """
        Get a security group by ID (includes all rules).

        Args:
            security_group_id: Security group ID

        Returns:
            Security group with its rules
        """
        group = super().get(security_group_id)
        if group.id != security_group_id:
            raise MTNCloudError("Security group ID does not match the request.")
        return group

    def get_by_name(self, name: str, *, resource_pool_id: int | None = None) -> SecurityGroup:
        """
        Get a security group by name.

        Args:
            name: Security group name

        Returns:
            Matching security group

        Raises:
            NotFoundError: If not found
        """

        def in_scope(group: SecurityGroup) -> bool:
            if resource_pool_id is None:
                return True
            if any(
                loc.zone_pool and loc.zone_pool.id == resource_pool_id for loc in group.locations
            ):
                return True
            if not group.locations or any(
                not loc.zone_pool or loc.zone_pool.id <= 0 for loc in group.locations
            ):
                raise MTNCloudError(f"Cannot verify project for security group {group.id}.")
            return False

        return self._get_exact(name, scope=in_scope)

    def resolve_ids(
        self,
        groups: Sequence[str | int],
        *,
        cloud_id: int,
        resource_pool_id: int,
        include_default: bool = False,
    ) -> List[int]:
        """Resolve exact names or numeric IDs within one project's provisioning options."""
        if any(type(i) is not int or i <= 0 for i in (cloud_id, resource_pool_id)):
            raise ValueError("cloud_id and resource_pool_id must be positive integers.")
        if isinstance(groups, (str, bytes)):
            raise ValueError("Specify a sequence of security groups.")
        options = self._http.get(
            "/options/zoneSecurityGroup", params={"zoneId": cloud_id, "poolId": resource_pool_id}
        ).get("data")
        if not isinstance(options, list) or any(
            not isinstance(row, dict)
            or type(row.get("id")) is not int
            or row["id"] <= 0
            or not isinstance(row.get("name"), str)
            for row in options
        ):
            raise MTNCloudError("Invalid security group options.")
        ids = []
        selectors: List[str | int] = ["default"] if include_default else []
        for selector in [*selectors, *groups]:
            if not (
                isinstance(selector, str)
                and selector.strip()
                or type(selector) is int
                and selector > 0
            ):
                raise ValueError("Use a security group name or positive ID.")
            matches = {
                row["id"]
                for row in options
                if selector in (row["id"], row["name"])
                or (
                    selector == "default"
                    and (
                        row["name"].lower() == "default"
                        or row["name"].lower().endswith("-default-sg")
                    )
                )
            }
            if not matches:
                raise NotFoundError(
                    f"Security group {selector!r} not found in project {resource_pool_id}."
                )
            if len(matches) > 1:
                raise ValueError(
                    f"Security group {selector!r} is ambiguous in project {resource_pool_id}."
                )
            ids.append(matches.pop())
        return list(dict.fromkeys(ids))

    def _ensure_active(self, group: SecurityGroup, active: bool | None) -> SecurityGroup:
        if active is not None and group.active != active:
            self._http.put(f"{self._path}/{group.id}", json={"securityGroup": {"active": active}})
            group = self.get(group.id)
            if group.active != active:
                raise MTNCloudError(f"Security group {group.id} did not confirm active={active}.")
        return group

    def wait_for_location(
        self,
        security_group_id: int,
        *,
        resource_pool_id: int,
        timeout: float = 300,
        poll_interval: float = 2,
    ) -> SecurityGroup:
        """Wait for one available cloud location in the expected project."""

        def read() -> SecurityGroup | None:
            try:
                return self.get(security_group_id)
            except NotFoundError:
                return None

        result = wait_for(
            read,
            lambda group: group is not None and self._located(group, resource_pool_id),
            description=f"security group {security_group_id} placement",
            timeout=timeout,
            interval=poll_interval,
        )
        assert result is not None
        return result

    @staticmethod
    def _located(group: SecurityGroup, project_id: int) -> bool:
        if not CloudRules.location_ready(group):
            return False
        project = group.locations[0].zone_pool
        if not project or project.id != project_id:
            raise MTNCloudError(f"Security group {group.id} has a different project.")
        return True

    def create(
        self,
        name: str,
        *,
        description: str | None = None,
        active: bool | None = None,
        cloud_id: int | None = None,
        resource_pool_id: int | None = None,
    ) -> SecurityGroup:
        """
        Create a security group.

        Args:
            name: Security group name
            description: Optional description

        Returns:
            Created security group
        """
        if active is None:
            active = True
        inherited = False
        if cloud_id is None and resource_pool_id is None:
            scope = scope_defaults(self._http)
            if scope.group is not None and scope.resource_pool is not None:
                project = project_scope(self._http)
                cloud_id, resource_pool_id = project.cloud_id, project.id
                inherited = True
        model = SecurityGroupCreate(
            name=name,
            description=description,
            active=active,
            cloud_id=cloud_id,
            resource_pool_id=resource_pool_id,
        )
        created = self._create(model.to_api_payload())
        if created.id <= 0:
            raise MTNCloudError(
                "Security group creation returned no valid ID. Inspect inventory before retrying."
            )
        try:
            group = self._ensure_active(created, active)
            if (
                inherited
                and resource_pool_id is not None
                and not self._located(group, resource_pool_id)
            ):
                return self.wait_for_location(
                    group.id, resource_pool_id=resource_pool_id, timeout=30
                )
            return group
        except MTNCloudError as error:
            error.response = {"security_group_id": created.id}
            raise

    def update(
        self,
        security_group_id: int,
        *,
        name: str | None = None,
        description: str | None = None,
        active: bool | None = None,
    ) -> SecurityGroup:
        """
        Update a security group.

        Args:
            security_group_id: Security group ID
            name: New name
            description: New description

        Returns:
            Updated security group
        """
        if active is None:
            active = self.get(security_group_id).active
            if active is None:
                raise MTNCloudError(
                    "Cannot determine current activation. Specify active explicitly."
                )
        model = SecurityGroupUpdate(name=name, description=description, active=active)
        response = self._http.put(f"{self._path}/{security_group_id}", json=model.to_api_payload())
        group = (
            self._parse_item(response)
            if "securityGroup" in response or "id" in response
            else self.get(security_group_id)
        )
        if group.id != security_group_id:
            raise MTNCloudError("Security group ID does not match the request.")
        return self._ensure_active(group, active)

    def delete(self, security_group_id: int) -> bool:
        """
        Delete a security group.

        Args:
            security_group_id: Security group ID

        Returns:
            True if deleted
        """
        return self._delete(security_group_id)

    # Rule management

    def list_rules(self, security_group_id: int) -> List[SecurityGroupRule]:
        """
        List rules for a security group.

        Rules are embedded in the GET /security-groups/{id} response.

        Args:
            security_group_id: Security group ID

        Returns:
            List of rules
        """
        sg = self.get(security_group_id)
        return sg.rules

    def create_rule(
        self,
        security_group_id: int,
        *,
        name: str | None = None,
        direction: Literal["ingress", "egress"] = "ingress",
        policy: Literal["accept", "deny"] = "accept",
        protocol: Literal["tcp", "udp", "icmp", "any"] | None = None,
        port_range: str | None = None,
        destination_port_range: str | None = None,
        source_type: Literal["cidr", "group", "instance", "all"] = "all",
        source: str | None = None,
        destination_type: Literal["cidr", "group", "instance", "all"] = "instance",
        destination: str | None = None,
        ethertype: Literal["IPv4", "IPv6"] | None = None,
        priority: int | None = None,
        enabled: bool | None = None,
    ) -> SecurityGroupRule:
        """
        Add a firewall rule to a security group.

        Args:
            security_group_id: Security group ID
            name: Rule display name
            direction: Traffic direction (`ingress` or `egress`)
            policy: Action (`accept` or `deny`)
            protocol: IP protocol (`tcp`, `udp`, `icmp`, `any`)
            port_range: Source port or range (e.g. `"22"`, `"8000-9000"`).
                MTN requires this field for TCP rules even when destination_port_range is set.
            destination_port_range: Destination port or range
            source_type: Source type (`cidr`, `group`, `instance`, `all`)
            source: Source CIDR or reference (required when source_type is `cidr`)
            destination_type: Destination type (`cidr`, `group`, `instance`, `all`)
            destination: Destination CIDR or reference
            ethertype: IP version (`IPv4` or `IPv6`)
            priority: Rule priority (lower = higher priority)
            enabled: Whether rule is active

        Returns:
            Created security group rule

        Example:
            # Allow SSH from anywhere
            cloud.security_groups.create_rule(
                sg_id,
                name="allow-ssh",
                direction="ingress",
                protocol="tcp",
                destination_port_range="22",
            )

            # Allow HTTPS from a specific CIDR
            cloud.security_groups.create_rule(
                sg_id,
                name="allow-https-corp",
                direction="ingress",
                protocol="tcp",
                destination_port_range="443",
                source_type="cidr",
                source="10.0.0.0/8",
            )
        """
        model = SecurityGroupRuleCreate(
            name=name,
            direction=direction,
            policy=policy,
            protocol=protocol,
            port_range=port_range,
            destination_port_range=destination_port_range,
            source_type=source_type,
            source=source,
            destination_type=destination_type,
            destination=destination,
            ethertype=ethertype,
            priority=priority,
            enabled=enabled,
        )
        path = f"{self._path}/{security_group_id}/rules"
        response = self._http.post(path, json=model.to_api_payload())
        rule_data = response.get("rule", response)
        return SecurityGroupRule.model_validate(rule_data)

    def update_rule(
        self,
        security_group_id: int,
        rule_id: int,
        *,
        name: str | None = None,
        direction: Literal["ingress", "egress"] | None = None,
        policy: Literal["accept", "deny"] | None = None,
        protocol: Literal["tcp", "udp", "icmp", "any"] | None = None,
        port_range: str | None = None,
        destination_port_range: str | None = None,
        source_type: Literal["cidr", "group", "instance", "all"] | None = None,
        source: str | None = None,
        destination_type: Literal["cidr", "group", "instance", "all"] | None = None,
        destination: str | None = None,
        ethertype: Literal["IPv4", "IPv6"] | None = None,
        priority: int | None = None,
        enabled: bool | None = None,
    ) -> SecurityGroupRule:
        """
        Update an existing security group rule.

        Args:
            security_group_id: Security group ID
            rule_id: Rule ID to update
            name: New display name
            direction: Traffic direction
            policy: Action (`accept` or `deny`)
            protocol: IP protocol
            port_range: Source port or range
            destination_port_range: Destination port or range
            source_type: Source type
            source: Source CIDR or reference
            destination_type: Destination type
            destination: Destination CIDR or reference
            ethertype: IP version
            priority: Rule priority
            enabled: Whether rule is active

        Returns:
            Updated security group rule
        """
        warnings.warn(
            "MTN may reject in-place rule edits. Use explicit rule creation and removal instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        model = SecurityGroupRuleUpdate(
            name=name,
            direction=direction,
            policy=policy,
            protocol=protocol,
            port_range=port_range,
            destination_port_range=destination_port_range,
            source_type=source_type,
            source=source,
            destination_type=destination_type,
            destination=destination,
            ethertype=ethertype,
            priority=priority,
            enabled=enabled,
        )
        path = f"{self._path}/{security_group_id}/rules/{rule_id}"
        response = self._http.put(path, json=model.to_api_payload())
        rule_data = response.get("rule", response)
        return SecurityGroupRule.model_validate(rule_data)

    def delete_rule(self, security_group_id: int, rule_id: int) -> bool:
        """
        Remove a rule from a security group.

        Args:
            security_group_id: Security group ID
            rule_id: Rule ID to delete

        Returns:
            True if deleted
        """
        path = f"{self._path}/{security_group_id}/rules/{rule_id}"
        self._http.delete(path)
        return True

    def create_cloud_rule(
        self,
        security_group_id: int,
        *,
        remote: str,
        protocol: Literal["tcp", "udp", "icmp"],
        destination_port_range: str | None = None,
        direction: Literal["ingress", "egress"] = "ingress",
        ethertype: Literal["IPv4", "IPv6"] | None = None,
        name: str = "",
    ) -> CloudRule:
        """Order and verify an enabled allow rule for a CIDR or project group UUID."""
        return CloudRules(self._http).create(
            self.get(security_group_id),
            remote=remote,
            protocol=protocol,
            destination_port_range=destination_port_range,
            direction=direction,
            ethertype=ethertype,
            name=name,
        )

    def get_cloud_rule(self, security_group_id: int, rule_id: str) -> CloudRule:
        """Submit a list workflow to verify a catalog rule's ownership marker."""
        rule = CloudRules(self._http).lookup(self.get(security_group_id), rule_id)
        if not rule:
            raise NotFoundError(resource_type="CloudRule", resource_id=rule_id)
        return rule

    def refresh_cloud_rule(self, rule: CloudRule) -> CloudRule:
        """Check native synchronization without ordering. Keep the receipt on incomplete reads."""
        return CloudRules.refresh(self.get(rule.security_group_id), rule)

    def delete_cloud_rule(self, rule: CloudRule) -> bool:
        """Recheck ownership and settings, then remove one managed rule."""
        return CloudRules(self._http).delete(self.get(rule.security_group_id), rule)
