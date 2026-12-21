"""Resource manager for MTN Cloud instances."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Dict, List, Literal

from mtn_cloud.config import MTNCloudConfig
from mtn_cloud.exceptions import ForbiddenError, MTNCloudError, NotFoundError, ValidationError
from mtn_cloud.models.group import Group
from mtn_cloud.models.instance import (
    AgentObservation,
    FloatingIP,
    Instance,
    InstanceCreate,
    InstanceNetwork,
    InstanceUpdate,
    InstanceVolume,
)
from mtn_cloud.models.plan import ServicePlan
from mtn_cloud.models.recovery import RecoveryPolicy
from mtn_cloud.models.resource_pool import ResourcePool
from mtn_cloud.models.snapshot import Snapshot
from mtn_cloud.placement import PlacementPolicy, check_write
from mtn_cloud.resources._compute import (
    GIB,
    agent_default,
    attachment_payload,
    check_networks,
    floating_pool,
    network_ids,
    new_disk,
)
from mtn_cloud.resources._defaults import OMITTED, merge_labels, merge_tags, scope_defaults
from mtn_cloud.resources.base import BaseResource, wait_for
from mtn_cloud.resources.projects import list_pools, resolve_cloud, resolve_group, select_pool
from mtn_cloud.resources.recovery import RecoveryResource
from mtn_cloud.resources.security_groups import SecurityGroupsResource


class InstancesResource(BaseResource[Instance]):
    """
    Manage MTN Cloud instances.

    Example:
        # List instances
        instances = cloud.instances.list()

        # Get instance
        instance = cloud.instances.get(123)

        # Create MTN Cloud instance
        instance = cloud.instances.create(
            name="MyInstanceName",
            cloud="MTNNG_CLOUD_AZ_1",
            type="MTN-CS10",
            group="MTNNG_CLOUD_AZ_1",
            layout=327,
            plan=6923,
            resource_pool_id="pool-214",
            availability_zone="Lagos-AZ-1-fd1",
            security_group="default",
            os_external_network_id="public-network-01",
        )

        # Instance actions
        cloud.instances.stop(123)
        cloud.instances.start(123)
        cloud.instances.restart(123)

        # Delete instance
        cloud.instances.delete(123)
    """

    _path = "/instances"
    _model = Instance
    _name = "instance"
    _list_key = "instances"
    _item_key = "instance"

    def _parse_item(self, data: dict[str, Any]) -> Instance:
        """Parse instance and bind resource manager."""
        instance = super()._parse_item(data)
        instance._set_resource(self)
        return instance

    def _parse_list(self, data: dict[str, Any]) -> list[Instance]:
        """Parse instance list and bind resource manager."""
        instances = super()._parse_list(data)
        for instance in instances:
            instance._set_resource(self)
        return instances

    def list(
        self,
        max_results: int | None = None,
        offset: int = 0,
        sort: str | None = None,
        direction: str | None = None,
        phrase: str | None = None,
        name: str | None = None,
        status: str | None = None,
        cloud_id: int | None = None,
        group_id: int | None = None,
        labels: list[str] | None = None,
        **filters: Any,
    ) -> list[Instance]:
        """
        List instances.

        Args:
            max_results: Maximum number of results
            offset: Pagination offset
            sort: Field to sort by
            direction: Sort direction ('asc' or 'desc')
            phrase: Search phrase
            name: Filter by name
            status: Filter by status
            cloud_id: Filter by cloud ID
            group_id: Filter by group ID
            labels: Filter by labels
            **filters: Additional filters

        Returns:
            List of instances
        """
        if name:
            filters["name"] = name
        if status:
            filters["status"] = status
        if cloud_id:
            filters["zoneId"] = cloud_id
        if group_id:
            filters["siteId"] = group_id
        if labels:
            filters["labels"] = ",".join(labels)

        return super().list(
            max_results=max_results,
            offset=offset,
            sort=sort,
            direction=direction,
            phrase=phrase,
            **filters,
        )

    def get(self, instance_id: int) -> Instance:
        """
        Get an instance by ID.

        Args:
            instance_id: Instance ID

        Returns:
            Instance object

        Raises:
            NotFoundError: If instance not found
        """
        return super().get(instance_id)

    def get_by_name(self, name: str, *, project_id: int | None = None) -> Instance:
        """
        Get an instance by name.

        Args:
            name: Instance name
            project_id: Require a matching resource pool in the VM configuration.

        Returns:
            Instance object

        Raises:
            NotFoundError: If instance not found
        """
        if project_id is None:
            return self._get_exact(name)
        if type(project_id) is not int or project_id <= 0:
            raise ValueError("project_id must be a positive integer.")
        return self._get_exact(name, scope=lambda vm: vm.project_id == project_id)

    def discover(
        self,
        *,
        group: str | int | None = None,
        cloud_id: int | None = None,
        resource_pool: str | int | None = None,
        name_regex: str | None = None,
    ) -> List[Instance]:
        """Find VMs in the selected scope across every page, ordered by name and ID."""
        rows = self._inventory(group, cloud_id, resource_pool, name_regex=name_regex)
        return sorted(rows, key=lambda vm: (vm.name or "", vm.id))

    def lookup(
        self,
        *,
        instance_id: int | None = None,
        name: str | None = None,
        group: str | int | None = None,
        cloud_id: int | None = None,
        resource_pool: str | int | None = None,
    ) -> Instance:
        """Require a unique VM in scope. Verify the detail record even for name lookups."""
        if (instance_id is None) == (name is None) or name is not None and not name.strip():
            raise ValueError("Specify exactly one instance ID or nonempty name")
        if instance_id is not None and (type(instance_id) is not int or instance_id <= 0):
            raise ValueError("Specify a positive instance ID")
        rows = self._inventory(group, cloud_id, resource_pool, instance_id=instance_id, name=name)
        if not rows:
            raise NotFoundError(resource_type="Instance", resource_id=instance_id or name)
        if len(rows) != 1:
            raise ValueError("Instance name is ambiguous in the selected scope")
        return rows[0]

    def _inventory(
        self,
        group: str | int | None,
        cloud_id: int | None,
        resource_pool: str | int | None,
        *,
        name_regex: str | None = None,
        instance_id: int | None = None,
        name: str | None = None,
    ) -> List[Instance]:
        scope = scope_defaults(
            self._http, group=group, cloud_id=cloud_id, resource_pool=resource_pool
        )
        site = resolve_group(self._http, scope.group) if scope.group is not None else None
        zone = scope.cloud_id
        if site and zone is not None:
            resolve_cloud(site, zone)
        code = None
        if scope.resource_pool is not None:
            if not site:
                raise ValueError("Select a group to resolve a project")
            zone = resolve_cloud(site, zone)
            code = select_pool(list_pools(self._http, site.id, zone), scope.resource_pool).code
        if instance_id is not None:
            vm = self.get(instance_id)
            if vm.id != instance_id:
                raise MTNCloudError("Instance detail returned a different ID")
            candidates = [vm]
        elif name is not None:
            candidates = []
            for item in self.iter_all(name=name, exact_name=name):
                detail = self.get(item.id)
                if detail.id != item.id or detail.name != name:
                    raise MTNCloudError("Instance identity changed during lookup")
                candidates.append(detail)
        else:
            candidates = list(self.iter_all(name_regex=name_regex))
        return [
            vm
            for vm in candidates
            if (site is None or vm.group_id == site.id)
            and (zone is None or vm.cloud_id == zone)
            and (code is None or vm.resource_pool_id == code)
        ]

    def create(
        self,
        name: str,
        *,
        cloud: str,
        type: str,
        group: str = OMITTED,
        layout: int,
        plan: int,
        resource_pool_id: str | int = OMITTED,
        description: str | None = None,
        environment: str | None = None,
        labels: List[str] | None = None,
        tags: Dict[str, str] | None = None,
        copies: int = 1,
        layout_size: int = 1,
        # MTN Cloud provisioning options
        availability_zone: str | None = None,
        security_group: str = "default",
        os_external_network_id: str | None = None,
        create_user: bool = True,
        # Provisioning automation
        workflow_id: int | None = None,
        shutdown_days: int | None = None,
        expire_days: int | None = None,
        create_backup: bool | None = None,
        security_groups: List[str] | None = None,
        ports: List[Dict[str, Any]] | None = None,
        volumes: List[InstanceVolume | Dict[str, Any]] | None = None,
        network_interfaces: List[InstanceNetwork | Dict[str, Any]] | None = None,
        options: Dict[str, Any] | None = None,
    ) -> Instance:
        """
        Create a new instance on MTN Cloud.

        Based on the Morpheus API specification for instance provisioning.

        Args:
            name: Instance name (required)
            cloud: Cloud name (e.g., 'MTNNG_CLOUD_AZ_1')
            type: Instance Type code (e.g., 'MTN-CS10')
            group: Group name (e.g., 'MTNNG_CLOUD_AZ_1') - will be resolved to ID automatically
            layout: Layout ID (e.g., 327)
            plan: Service plan ID (e.g., 6923)
            resource_pool_id: Resource pool, as the code ('pool-214') or numeric ID (214).
                Discover it with `list_resource_pools()` or `get_resource_pool()`.
            description: Instance description
            environment: Environment code
            labels: Labels (keywords) list
            tags: Metadata tags dict (e.g., {"env": "prod"})
            copies: Number of copies to provision
            layout_size: Multiply factor of containers/vms
            availability_zone: Availability zone (e.g., 'Lagos-AZ-1-fd1')
            security_group: Security group name (default: 'default')
            os_external_network_id: External network for floating IP (e.g., 'public-network-01')
            create_user: Create your user on the instance (default: True)
            workflow_id: Automation workflow ID
            shutdown_days: Automation shutdown days
            expire_days: Automation expiration days
            create_backup: Create backups
            security_groups: List of security group names
            ports: Exposed ports (list of {name, port} dicts)
            volumes: List of volumes to attach
            network_interfaces: List of network interfaces
            options: Additional options

        Returns:
            Created instance

        Example:
            # MTN Cloud instance creation
            instance = cloud.instances.create(
                name="MyInstanceName",
                cloud="MTNNG_CLOUD_AZ_1",
                type="MTN-CS10",
                group="MTNNG_CLOUD_AZ_1",
                layout=327,
                plan=6923,
                resource_pool_id="pool-214",
                availability_zone="Lagos-AZ-1-fd1",
                security_group="default",
                os_external_network_id="public-network-01",
                volumes=[
                    InstanceVolume(name="root", size=10, storage_type=11),
                ],
                network_interfaces=[
                    InstanceNetwork(network_id="network-298", ip_address="192.168.100.40"),
                ],
            )
        """
        scope = scope_defaults(
            self._http,
            group=None if group is OMITTED else group,
            availability_zone=availability_zone,
        )
        if scope.group is None:
            raise ValueError("Select a group for instance creation")
        site = resolve_group(self._http, scope.group)
        group_id = site.id
        if resource_pool_id is OMITTED:
            if scope.resource_pool is None:
                raise ValueError("Select a resource pool for instance creation")
            resource_pool_id = self._resolve_provision_pool(
                scope.resource_pool, site, scope.cloud_id
            )
        resource_pool_id = self._normalize_resource_pool_id(resource_pool_id)
        availability_zone = scope.availability_zone
        labels = merge_labels(self._http, labels)
        tags = merge_tags(self._http, tags)
        return self._submit_instance(
            name=name,
            cloud=cloud,
            type=type,
            group_id=group_id,
            layout=layout,
            plan=plan,
            description=description,
            environment=environment,
            labels=labels or [],
            tags=tags or {},
            copies=copies,
            layout_size=layout_size,
            resource_pool_id=resource_pool_id,
            availability_zone=availability_zone,
            security_group=security_group,
            os_external_network_id=os_external_network_id,
            create_user=create_user,
            workflow_id=workflow_id,
            shutdown_days=shutdown_days,
            expire_days=expire_days,
            create_backup=create_backup,
            security_groups=security_groups,
            ports=ports,
            volumes=volumes or [],
            network_interfaces=network_interfaces or [],
            options=options or {},
        )

    def _submit_instance(self, *, zone_id: int | None = None, **fields: Any) -> Instance:
        # Both paths use the same typed request. Never resolve the selected group twice.
        payload = InstanceCreate.model_validate(fields).to_api_payload()
        if zone_id is not None:
            payload["zoneId"] = zone_id
        return self._create(payload)

    def provision(
        self,
        name: str,
        *,
        type: str,
        group: str = OMITTED,
        plan: str | int,
        resource_pool: str | int | None = None,
        cloud: str | None = None,
        cloud_id: int | None = None,
        availability_zone: str | None = None,
        security_group: str = "default",
        wait: bool = True,
        power_state: Literal["running", "stopped", "suspended"] | None = None,
        timeout: int = 600,
        dry_run: bool = False,
        network_id: int | None = None,
        additional_network_ids: Sequence[int] = (),
        data_volumes: dict[str, int] | None = None,
        install_agent: bool | None = None,
        floating_ip_pool: str | None = None,
        description: str | None = None,
        environment: str | None = None,
        labels: List[str] | None = None,
        tags: Dict[str, str] | None = None,
        copies: int = 1,
        layout_size: int = 1,
        os_external_network_id: str | None = None,
        create_user: bool = True,
        workflow_id: int | None = None,
        shutdown_days: int | None = None,
        expire_days: int | None = None,
        create_backup: bool | None = None,
        security_groups: List[str] | None = None,
        ports: List[Dict[str, Any]] | None = None,
        volumes: List[InstanceVolume | Dict[str, Any]] | None = None,
        network_interfaces: List[InstanceNetwork | Dict[str, Any]] | None = None,
        options: Dict[str, Any] | None = None,
    ) -> Instance | Dict[str, Any]:
        """
        Provision an instance from human-friendly names.

        A guided wrapper over :meth:`create` that resolves the IDs an instance
        needs from names you already know:

        - ``layout`` from the instance type ``code``
        - ``plan`` ID from a plan name (or verify a numeric ID)
        - ``resource_pool_id`` from a pool name (or auto-selected when the group
          has exactly one pool)
        - ``cloud`` defaults to the selected zone name, falling back to the group name

        Args:
            name: Instance name
            type: Instance type code (e.g. ``"MTN-CS10"``)
            group: Exact group name
            plan: Service plan name (resolved) or numeric ID
            resource_pool: Pool name, code, or numeric ID. If omitted, the group's
                single pool is used; if the group has several, an error lists them.
            cloud: Cloud/zone name; defaults to the selected zone name or group.
            cloud_id: Required when the group has multiple clouds.
            availability_zone: Availability zone (e.g. ``"Lagos-AZ-1-fd1"``)
            security_group: Security group name (default ``"default"``)
            wait: Block until the instance is running (default True)
            timeout: Max seconds to wait when ``wait`` is True
            dry_run: Return resolved settings. With network_id this includes the exact payload.
            network_id: Primary network. Enables scoped placement and automatic root sizing.
            additional_network_ids: Secondary networks in the same project.
            data_volumes: Named data disks and whole GiB sizes.
            install_agent: Request guest agent installation.
            floating_ip_pool: Allocate a floating address from this named pool.
            **: Remaining options pass straight through to :meth:`create`

        Returns:
            The created :class:`Instance` (running if ``wait``), or the resolved
            config dict when ``dry_run`` is True.

        Raises:
            NotFoundError: If the group or instance type cannot be resolved
            ValidationError: If the plan or resource pool cannot be resolved

        Example:
            instance = cloud.instances.provision(
                name="web-01",
                type="MTN-CS10",
                group="MTNNG_CLOUD_AZ_1",
                plan="G2S4",
                resource_pool="my-project",
            )
        """
        if power_state is not None and (
            not wait or power_state not in ("running", "stopped", "suspended")
        ):
            raise ValidationError("A valid power_state requires wait=True")
        scope = scope_defaults(
            self._http,
            group=None if group is OMITTED else group,
            cloud_id=cloud_id,
            resource_pool=resource_pool,
            availability_zone=availability_zone,
        )
        if scope.group is None:
            raise ValueError("Select a group for provisioning")
        resource_pool = scope.resource_pool
        availability_zone = scope.availability_zone
        labels = merge_labels(self._http, labels)
        tags = merge_tags(self._http, tags)
        grp = resolve_group(self._http, scope.group)
        zone_id = resolve_cloud(grp, scope.cloud_id)
        group_name = grp.name or str(scope.group)
        zone_name = next((z.get("name") for z in grp.zones if z.get("id") == zone_id), None)
        if cloud and zone_name and cloud != zone_name:
            raise ValidationError(f"Cloud {cloud!r} does not match cloud ID {zone_id}.")
        cloud_name = cloud or zone_name or group_name
        if options and "resourcePoolId" in options:
            raise ValidationError("Use resource_pool instead of overriding options.resourcePoolId.")

        from mtn_cloud.resources.instance_types import InstanceTypesResource

        instance_type = InstanceTypesResource(self._http).get_by_code(type)
        layout_id = instance_type.default_layout_id
        if layout_id is None:
            raise ValidationError(f"Instance type '{type}' has no available layout.")

        pool_code = self._resolve_provision_pool(resource_pool, grp, zone_id)
        selected_plan = self._resolve_plan(
            plan,
            zone_id=zone_id,
            layout_id=layout_id,
            group_id=grp.id,
            resource_pool_id=pool_code,
        )

        plan_id = int(selected_plan["id"])
        if network_id is None and (
            additional_network_ids or data_volumes or install_agent is not None or floating_ip_pool
        ):
            raise ValidationError("Provide network_id for explicit VM placement")
        if dry_run and network_id is None:
            return {
                "name": name,
                "cloud": cloud_name,
                "type": type,
                "group": group_name,
                "layout": layout_id,
                "plan": plan_id,
                "resource_pool_id": pool_code,
                "availability_zone": availability_zone,
                "security_group": security_group,
                **({"labels": labels} if labels is not None else {}),
                **({"tags": tags} if tags is not None else {}),
            }

        request = InstanceCreate.model_validate(
            {
                "name": name,
                "cloud": cloud_name,
                "type": type,
                "group_id": grp.id,
                "layout": layout_id,
                "plan": plan_id,
                "resource_pool_id": pool_code,
                "availability_zone": availability_zone,
                "security_group": security_group,
                "description": description,
                "environment": environment,
                "labels": labels or [],
                "tags": tags or {},
                "copies": copies,
                "layout_size": layout_size,
                "os_external_network_id": os_external_network_id,
                "create_user": create_user,
                "workflow_id": workflow_id,
                "shutdown_days": shutdown_days,
                "expire_days": expire_days,
                "create_backup": create_backup,
                "security_groups": security_groups,
                "ports": ports,
                "volumes": volumes or [],
                "network_interfaces": network_interfaces or [],
                "options": options or {},
            }
        )
        payload = request.to_api_payload()
        payload["zoneId"] = zone_id
        if network_id is not None:
            if any(
                isinstance(value, bool) or not isinstance(value, int) or value <= 0
                for value in (shutdown_days, expire_days, workflow_id)
                if value is not None
            ):
                raise ValidationError(
                    "Workflow IDs and shutdown or expiration days must be positive integers"
                )
            if network_interfaces or volumes or options or copies != 1 or layout_size != 1:
                raise ValidationError(
                    "Explicit network_id requires one VM and dedicated attachment arguments"
                )
            if floating_ip_pool and os_external_network_id:
                raise ValidationError("Select only one floating address source")
            size = selected_plan.get("maxStorage")
            if not isinstance(size, int) or size < GIB or size % GIB:
                raise ValidationError("Expected whole GiB plan storage in bytes")
            project_id = int(pool_code.removeprefix("pool-"))
            ids = [network_id, *additional_network_ids]
            check_networks(self._http, ids, grp.id, zone_id, project_id)
            groups = SecurityGroupsResource(self._http).resolve_ids(
                [g for g in [security_group, *(security_groups or [])] if g != "default"],
                cloud_id=zone_id,
                resource_pool_id=project_id,
                include_default=True,
            )
            payload["securityGroups"] = [{"id": i} for i in groups]
            payload["copies"] = 1
            payload["networkInterfaces"] = [
                {"network": {"id": f"network-{nid}"}, "primaryInterface": index == 0}
                for index, nid in enumerate(ids)
            ]
            payload["volumes"] = [
                new_disk("root", size // GIB, root=True),
                *(new_disk(k, v) for k, v in (data_volumes or {}).items()),
            ]
            config = payload["config"]
            config.pop("securityGroup", None)
            if install_agent is None:
                install_agent = agent_default(self._http, network_id)
            config["noAgent"] = not install_agent
            if floating_ip_pool:
                config["osExternalNetworkId"] = floating_pool(
                    self._http,
                    floating_ip_pool,
                    network_id,
                    zoneId=zone_id,
                    resourcePoolId=pool_code,
                )
            vm = payload["instance"]
            vm.pop("cloud", None)
            if "tags" in vm:
                payload["tags"] = vm.pop("tags")
            for field, value in (
                ("expireDays", expire_days),
                ("shutdownDays", shutdown_days),
                ("createBackup", create_backup),
            ):
                if value is not None:
                    vm[field] = value
                    config.pop(field, None)
            policy = self._http.config.placement_policy
            if isinstance(policy, PlacementPolicy):
                if create_backup is None:
                    vm["createBackup"] = False
                if not wait and not dry_run:
                    raise ValidationError("Placement enforcement requires wait=True")
                if dry_run:
                    check_write(self._http, policy, "POST", "/instances", payload)
            if dry_run:
                return payload
        instance = self._create(payload)
        if not wait:
            return instance
        running = self.wait_until_running(instance.id, timeout=timeout)
        if running.id != instance.id:
            raise MTNCloudError(f"Could not confirm the identity of instance {instance.id}")
        if network_id is not None:
            if isinstance(policy, PlacementPolicy):
                row = self._http.get(f"/instances/{instance.id}", sensitive=True)["instance"]
                actual = policy.instance(self._http, row)
                if row.get("id") != instance.id or actual != policy.scope(
                    grp.id, zone_id, project_id
                ):
                    raise ForbiddenError(f"Check placement of instance {instance.id}")
            if floating_ip_pool and not running.external_ip:
                raise MTNCloudError(
                    f"VM {instance.id} is running. Check the requested floating IP before retrying."
                )
        if power_state in ("stopped", "suspended"):
            return self.set_power(instance.id, power_state, timeout=timeout)
        return running

    def get_service_plan(
        self,
        plan: str | int,
        *,
        zone_id: int,
        layout_id: int,
        group_id: int,
        resource_pool_id: str | int,
    ) -> ServicePlan:
        """Read one plan within the selected project and layout by ID, code or name."""
        selected = self._resolve_plan(
            plan,
            zone_id=zone_id,
            layout_id=layout_id,
            group_id=group_id,
            resource_pool_id=resource_pool_id,
        )
        return ServicePlan.model_validate(selected)

    def _resolve_plan_id(self, plan: str | int, **scope: Any) -> int:
        return int(self._resolve_plan(plan, **scope)["id"])

    def _resolve_plan(
        self,
        plan: str | int,
        *,
        zone_id: int,
        layout_id: int,
        group_id: int,
        resource_pool_id: str | int | None = None,
    ) -> dict[str, Any]:
        """Validate IDs as well as exact names and codes in the selected project."""
        if isinstance(plan, bool) or not isinstance(plan, str | int):
            raise ValidationError("A plan name, code or numeric ID is required.")
        if isinstance(plan, str) and not plan.strip():
            raise ValidationError("Service plan must not be empty.")
        numeric = isinstance(plan, int) or plan.isdecimal()
        plans = self.list_service_plans(
            zone_id=zone_id,
            layout_id=layout_id,
            group_id=group_id,
            resource_pool_id=resource_pool_id,
        )
        matches = [
            p
            for p in plans
            if (
                str(p.get("id")) == str(plan) if numeric else plan in (p.get("name"), p.get("code"))
            )
        ]
        if len(matches) > 1:
            raise ValidationError(f"Service plan {plan!r} is ambiguous in this project.")
        if matches:
            plan_id = matches[0].get("id")
            if isinstance(plan_id, (int, str)) and str(plan_id).isdecimal() and int(plan_id) > 0:
                return matches[0]
            raise ValidationError("Selected plan has no valid ID.")

        available = ", ".join(sorted(str(p.get("name")) for p in plans)) or "none"
        raise ValidationError(
            f"Service plan {plan!r} not found for this type/zone. Available: {available}"
        )

    def _resolve_provision_pool(
        self, resource_pool: str | int | None, group: Group, cloud_id: int | None = None
    ) -> str:
        """Validate the pool even when a numeric ID was supplied."""
        pools = self.list_resource_pools(cloud_id=resolve_cloud(group, cloud_id), group_id=group.id)
        if resource_pool is not None:
            return select_pool(pools, resource_pool).code
        if not pools:
            raise ValidationError(
                f"Group '{group.name}' has no resource pool. Create a project first."
            )
        if len(pools) > 1:
            names = ", ".join(sorted(p.name or p.code for p in pools))
            raise ValidationError(
                f"Group '{group.name}' has multiple resource pools; "
                f"pass resource_pool=. Available: {names}"
            )
        return pools[0].code

    @staticmethod
    def _normalize_resource_pool_id(value: str | int) -> str:
        """
        Normalize a resource pool reference to its code form.

        Accepts the numeric pool ID (``213`` or ``"213"``) or the full
        code (``"pool-213"``) and always returns the code form.

        Args:
            value: Resource pool ID or code

        Returns:
            Pool code (e.g. ``"pool-213"``)
        """
        text = str(value).strip()
        if text.isdigit():
            return f"pool-{text}"
        return text

    def update(
        self,
        instance_id: int,
        name: str | None = None,
        description: str | None = None,
        labels: List[str] | None = None,
        *,
        environment: str | None = None,
        tags: Dict[str, str] | None = None,
        apply_defaults: bool = True,
    ) -> Instance:
        """
        Update an instance.

        Args:
            instance_id: Instance ID
            name: New name
            description: New description
            labels: New labels
            apply_defaults: Set False for exact label and tag replacement on existing VMs.

        Returns:
            Updated instance
        """
        if apply_defaults and labels is not None:
            labels = merge_labels(self._http, labels)
        if apply_defaults and tags is not None:
            tags = merge_tags(self._http, tags)
        update_model = InstanceUpdate(
            name=name,
            description=description,
            labels=labels,
        )
        payload = update_model.to_api_payload()
        if environment is not None:
            payload["instance"]["instanceContext"] = environment
        if tags is not None:
            payload["instance"]["tags"] = [{"name": k, "value": v} for k, v in tags.items()]
        response = self._http.put(f"/instances/{instance_id}", json=payload)
        if "instance" in response or "id" in response:
            return self._parse_item(response)
        return self.get(instance_id)

    def delete(
        self,
        instance_id: int,
        preserve_volumes: bool = False,
        force: bool = False,
        *,
        wait: bool = False,
        timeout: float = 600,
        recovery_protection: RecoveryPolicy | None = None,
    ) -> bool:
        """
        Delete an instance.

        Args:
            instance_id: Instance ID
            preserve_volumes: Keep volumes after deletion
            force: Force delete

        Returns:
            True if deleted successfully
        """
        config = getattr(self._http, "config", None)
        if isinstance(config, MTNCloudConfig):
            for policy in config.recovery_protection:
                if policy.instance_id == instance_id:
                    if recovery_protection is not None and recovery_protection != policy:
                        raise ForbiddenError("Cannot override the client recovery policy")
                    recovery_protection = policy
                    break
        params = {}
        if preserve_volumes:
            params["preserveVolumes"] = "on"
        if force:
            params["force"] = "on"

        if wait or recovery_protection is not None:
            try:
                existing = self.get(instance_id)
            except NotFoundError:
                return True
            if existing.id != instance_id:
                raise MTNCloudError("Instance identity changed")
            if existing.status.lower() in {
                "pendingremoval",
                "pendingdelete",
                "removing",
                "deleting",
            }:
                self.wait_until_deleted(instance_id, timeout=timeout)
                return True
        if recovery_protection is not None:
            if recovery_protection.instance_id != instance_id:
                raise ValueError("Recovery policy targets a different VM")
            with self._http.recovery_locks[instance_id]:
                review = RecoveryResource(self._http).readiness(recovery_protection)
                if not review.ready:
                    raise ForbiddenError(
                        "Recovery protection blocked deletion. "
                        + ", ".join(review.violations + review.unresolved)
                    )
                self._delete(instance_id, params=params)
                self.wait_until_deleted(instance_id, timeout=timeout)
                return True
        self._delete(instance_id, params=params)
        if wait:
            self.wait_until_deleted(instance_id, timeout=timeout)
        return True

    def wait_until_deleted(self, instance_id: int, *, timeout: float = 600) -> None:
        """Confirm deletion by ID without submitting another DELETE."""
        wait_for(
            lambda: self.exists(instance_id),
            lambda exists: not exists,
            timeout=timeout,
            description=f"deletion of instance {instance_id}",
        )

    # Instance actions
    def start(self, instance_id: int) -> Instance:
        """
        Start an instance.

        Args:
            instance_id: Instance ID

        Returns:
            Updated instance
        """
        path = f"{self._path}/{instance_id}/start"
        self._http.put(path)
        return self.get(instance_id)

    def stop(self, instance_id: int) -> Instance:
        """
        Stop an instance.

        Args:
            instance_id: Instance ID

        Returns:
            Updated instance
        """
        path = f"{self._path}/{instance_id}/stop"
        self._http.put(path)
        return self.get(instance_id)

    def restart(self, instance_id: int, *, wait: bool = False, timeout: float = 600) -> Instance:
        """
        Restart an instance.

        Args:
            instance_id: Instance ID

        Returns:
            Updated instance
        """
        path = f"{self._path}/{instance_id}/restart"
        if not wait:
            self._http.put(path)
            return self.get(instance_id)
        before = self._checked_vm(instance_id)
        self._http.put(path, params={"server": "true"})
        changed = False

        def restarted(vm: Instance) -> bool:
            nonlocal changed
            if vm.status in ("restarting", "rebooting") or (
                before.status_date and vm.status_date and vm.status_date != before.status_date
            ):
                changed = True
            return changed and vm.status in ("running", "warning")

        return wait_for(
            lambda: self._checked_vm(instance_id),
            restarted,
            timeout=timeout,
            description=f"restart of instance {instance_id}",
        )

    def suspend(self, instance_id: int) -> Instance:
        """
        Suspend an instance.

        Args:
            instance_id: Instance ID

        Returns:
            Updated instance
        """
        path = f"{self._path}/{instance_id}/suspend"
        self._http.put(path)
        return self.get(instance_id)

    def resize(
        self,
        instance_id: int,
        plan_id: int,
    ) -> Instance:
        """
        Resize an instance to a different service plan.

        Args:
            instance_id: Instance ID
            plan_id: New service plan ID

        Returns:
            Updated instance
        """
        path = f"{self._path}/{instance_id}/resize"
        payload = {"instance": {"plan": {"id": plan_id}}}
        self._http.put(path, json=payload)
        return self.get(instance_id)

    def change_plan(self, instance_id: int, plan: str | int, *, timeout: float = 900) -> Instance:
        """Resize within the current project after confirming that only the root disk exists."""
        vm, _ = self._details(instance_id)
        layout = (vm.layout or {}).get("id")
        if (
            not layout
            or not vm.cloud_id
            or not vm.group_id
            or not vm.project_id
            or not vm.plan
            or not vm.is_running
            or len(vm.volumes) != 1
            or vm.volumes[0].get("rootVolume") is not True
        ):
            raise ValidationError(
                "Plan changes require one running server with a verified root disk and no data disks"
            )
        selected = self.get_service_plan(
            plan,
            zone_id=vm.cloud_id,
            layout_id=layout,
            group_id=vm.group_id,
            resource_pool_id=vm.project_id,
        )
        if selected.id == vm.plan.id:
            return vm
        current_size = vm.volumes[0].get("size")
        if (
            not current_size
            or not selected.max_storage
            or selected.max_storage % GIB
            or selected.max_storage < current_size * GIB
        ):
            raise ValidationError("Cannot shrink or verify the root disk for this plan")
        self._http.put(
            f"/instances/{instance_id}/resize", json={"instance": {"plan": {"id": selected.id}}}
        )
        return wait_for(
            lambda: self._checked_vm(instance_id),
            lambda current: (
                current.is_running and current.plan is not None and current.plan.id == selected.id
            ),
            timeout=timeout,
            description=f"plan of instance {instance_id}",
        )

    def wait_for_status(
        self,
        instance_id: int,
        target_status: str,
        timeout: int = 300,
        poll_interval: int = 5,
    ) -> Instance:
        """
        Wait for an instance to reach a specific status.

        Args:
            instance_id: Instance ID
            target_status: Target status to wait for
            timeout: Maximum wait time in seconds
            poll_interval: Time between status checks

        Returns:
            Instance in target status

        Raises:
            TimeoutError: If timeout is reached
        """

        def ready(vm: Instance) -> bool:
            if vm.status.lower() == target_status.lower():
                return True
            if vm.status.lower() in {"failed", "error"}:
                raise RuntimeError(
                    f"Instance {instance_id} entered failed state: {vm.status_message}"
                )
            return False

        return wait_for(
            lambda: self.get(instance_id),
            ready,
            timeout=timeout,
            interval=poll_interval,
            description=f"instance {instance_id} to reach {target_status}",
        )

    def wait_until_running(
        self,
        instance_id: int,
        timeout: int = 300,
    ) -> Instance:
        """
        Wait for an instance to be running.

        Args:
            instance_id: Instance ID
            timeout: Maximum wait time in seconds

        Returns:
            Running instance
        """
        return self.wait_for_status(instance_id, "running", timeout=timeout)

    def wait_until_stopped(
        self,
        instance_id: int,
        timeout: int = 300,
    ) -> Instance:
        """
        Wait for an instance to be stopped.

        Args:
            instance_id: Instance ID
            timeout: Maximum wait time in seconds

        Returns:
            Stopped instance
        """
        return self.wait_for_status(instance_id, "stopped", timeout=timeout)

    def get_console(self, instance_id: int) -> dict[str, Any]:
        """
        Get console access information for an instance.

        Args:
            instance_id: Instance ID

        Returns:
            Console access info (URL, credentials)
        """
        path = f"{self._path}/{instance_id}/console"
        return self._http.get(path)

    def get_history(
        self,
        instance_id: int,
        max_results: int | None = None,
    ) -> List[Dict[str, Any]]:
        """
        Get instance history/events.

        Args:
            instance_id: Instance ID
            max_results: Maximum results

        Returns:
            List of history events
        """
        path = f"{self._path}/{instance_id}/history"
        params: Dict[str, Any] = {}
        if max_results:
            params["max"] = max_results

        response = self._http.get(path, params=params)
        result: List[Dict[str, Any]] = response.get("processes", [])
        return result

    # Snapshot management

    def list_snapshots(self, instance_id: int, *, exact_name: str | None = None) -> List[Snapshot]:
        """
        List snapshots for an instance.

        Args:
            instance_id: Instance ID

        Returns:
            List of snapshots
        """
        rows = RecoveryResource(self._http).snapshots(instance_id)
        return [row for row in rows if exact_name is None or row.name == exact_name]

    def create_snapshot(
        self, instance_id: int, name: str, *, description: str | None = None, timeout: float = 600
    ) -> Snapshot:
        """Create a snapshot once and wait for the new snapshot to become available."""
        return RecoveryResource(self._http).create_snapshot(instance_id, name, description, timeout)

    def restore_snapshot(
        self, instance_id: int, snapshot_id: int, *, snapshot_name: str, confirm: str
    ) -> bool:
        """Confirm the exact VM, snapshot ID and name before submitting a rollback."""
        if not snapshot_name.strip() or confirm != f"RESTORE {instance_id}/{snapshot_id}":
            raise ValueError(
                "Provide the exact snapshot name and confirm='RESTORE instance_id/snapshot_id'"
            )
        return self.revert_snapshot(instance_id, snapshot_id, expected_name=snapshot_name)

    def revert_snapshot(
        self, instance_id: int, snapshot_id: int, *, expected_name: str | None = None
    ) -> bool:
        """Submit rollback of a stopped VM. Inspect MTN activity for completion."""
        return RecoveryResource(self._http).change_snapshot(
            instance_id, snapshot_id, revert=True, expected_name=expected_name
        )

    def delete_snapshot(
        self,
        instance_id: int,
        snapshot_id: int,
        *,
        expected_name: str | None = None,
        timeout: float = 600,
    ) -> bool:
        """Verify snapshot membership on this VM and wait for removal."""
        return RecoveryResource(self._http).change_snapshot(
            instance_id, snapshot_id, revert=False, expected_name=expected_name, timeout=timeout
        )

    # Provisioning discovery

    def list_service_plans(
        self,
        zone_id: int | None = None,
        layout_id: int | None = None,
        group_id: int | None = None,
        *,
        resource_pool_id: str | int | None = None,
    ) -> List[Dict[str, Any]]:
        """
        List service plans available for provisioning.

        Unlike the admin-level plans endpoint, this is scoped to the
        provisioning context so it respects account permissions.

        Args:
            zone_id: Cloud/zone ID to filter plans (use project.cloud_id)
            layout_id: Layout ID to filter compatible plans
            group_id: Group/site ID to filter plans
            resource_pool_id: Pool code ("pool-230") or numeric ID. Required by
                MTN OpenStack layouts; discover it with list_resource_pools().

        Returns:
            List of plan dicts with id, name, maxCpu, maxMemory, maxStorage
        """
        params: Dict[str, Any] = {}
        if zone_id is not None:
            params["zoneId"] = zone_id
        if layout_id is not None:
            params["layoutId"] = layout_id
        if group_id is not None:
            params["siteId"] = group_id

        if resource_pool_id is not None:
            params["resourcePoolId"] = self._normalize_resource_pool_id(resource_pool_id)

        response = self._http.get("/instances/service-plans", params=params or None)
        plans = response.get("plans")
        if (
            response.get("success") is False
            or not isinstance(plans, list)
            or not all(isinstance(p, dict) for p in plans)
        ):
            raise MTNCloudError("Invalid service plan inventory.")
        return plans

    def list_resource_pools(
        self,
        group: str | int | None = None,
        *,
        cloud_id: int | None = None,
        group_id: int | None = None,
        provision_type_code: str = "openstack",
    ) -> List[ResourcePool]:
        """
        List resource pools available for provisioning.

        A resource pool is where an instance is hosted; you must know your
        resource pool before creating an instance. The pool's ``code``
        (e.g. ``"pool-214"``) is what you pass as ``resource_pool_id`` to
        :meth:`create`.

        The simplest call passes a group name (or ID) and resolves the
        cloud/zone automatically::

            pools = cloud.instances.list_resource_pools(group="MTNNG_CLOUD_AZ_1")

        For full control (or to skip the group lookup), pass ``cloud_id`` and
        ``group_id`` explicitly.

        Args:
            group: Group name or ID. When given, ``cloud_id`` and ``group_id``
                are resolved from it automatically.
            cloud_id: Cloud/zone ID. Required if ``group`` is not given.
            group_id: Group/site ID. Required if ``group`` is not given.
            provision_type_code: Provisioning type (default ``"openstack"``)

        Returns:
            List of resource pools

        Raises:
            ValueError: If neither ``group`` nor both ``cloud_id``/``group_id``
                are provided, or the group has no associated cloud.

        Example:
            # Simplest: by group name
            for pool in cloud.instances.list_resource_pools(group="MTNNG_CLOUD_AZ_1"):
                print(f"{pool.code}: {pool.name}")

            # Explicit IDs (advanced)
            pools = cloud.instances.list_resource_pools(cloud_id=4, group_id=621)
        """
        scope = scope_defaults(self._http, group=group, cloud_id=cloud_id)
        cloud_id = scope.cloud_id
        if group_id is None:
            group = scope.group
        if group is not None:
            grp = resolve_group(self._http, group)
            if group_id is not None and group_id != grp.id:
                raise ValueError("group_id does not match the selected group.")
            group_id = grp.id
            cloud_id = resolve_cloud(grp, cloud_id)
        if cloud_id is None or group_id is None:
            raise ValueError("Provide either `group`, or both `cloud_id` and `group_id`.")
        return list_pools(self._http, group_id, cloud_id, provision_type_code)

    def get_resource_pool(
        self,
        name: str,
        *,
        group: str | int | None = None,
        cloud_id: int | None = None,
        group_id: int | None = None,
        provision_type_code: str = "openstack",
    ) -> ResourcePool:
        """
        Get a single resource pool by name or code.

        Args:
            name: Resource pool display name or code (e.g. ``"pool-214"``)
            group: Group name or ID (resolves cloud/zone automatically)
            cloud_id: Cloud/zone ID. Required if ``group`` is not given.
            group_id: Group/site ID. Required if ``group`` is not given.
            provision_type_code: Provisioning type (default ``"openstack"``)

        Returns:
            Matching resource pool

        Raises:
            NotFoundError: If no pool matches ``name``

        Example:
            pool = cloud.instances.get_resource_pool(
                "my-project",
                group="MTNNG_CLOUD_AZ_1",
            )
            cloud.instances.create(..., resource_pool_id=pool.code)
        """
        pools = self.list_resource_pools(
            group=group,
            cloud_id=cloud_id,
            group_id=group_id,
            provision_type_code=provision_type_code,
        )
        return select_pool(pools, name)

    def _checked_vm(self, instance_id: int) -> Instance:
        vm = self.get(instance_id)
        if instance_id < 1 or vm.id != instance_id:
            raise MTNCloudError("Unexpected instance identity")
        if vm.status.lower() in {"failed", "error"}:
            raise MTNCloudError(f"Instance {instance_id} entered {vm.status}")
        return vm

    def set_power(
        self,
        instance_id: int,
        state: Literal["running", "stopped", "suspended"],
        *,
        timeout: float = 600,
    ) -> Instance:
        """Submit a power change at most once, then poll for a stable state."""
        actions = {"running": "start", "stopped": "stop", "suspended": "suspend"}
        if state not in actions:
            raise ValueError("Invalid power state")
        vm = self._checked_vm(instance_id)
        current = "running" if vm.status == "warning" else vm.status
        if current == state:
            return vm
        if current in actions:
            self._http.put(
                f"/instances/{instance_id}/{actions[state]}",
                params=None if state == "suspended" else {"server": "true"},
            )
        elif (
            current
            != {"running": "starting", "stopped": "stopping", "suspended": "suspending"}[state]
        ):
            raise ValidationError(f"Instance {instance_id} is not stable")
        return wait_for(
            lambda: self._checked_vm(instance_id),
            lambda item: item.status == state or state == "running" and item.status == "warning",
            timeout=timeout,
            description=f"instance {instance_id} to be {state}",
        )

    def list_floating_ips(
        self, *, project_id: int | None = None, exact_name: str | None = None
    ) -> List[FloatingIP]:
        """External addresses reported by visible instances. Detached addresses are excluded."""
        return [
            FloatingIP(id=vm.id, name=vm.name, address=vm.external_ip)
            for vm in self.iter_all(exact_name=exact_name)
            if vm.external_ip and (project_id is None or vm.project_id == project_id)
        ]

    def set_floating_ip(
        self,
        instance_id: int,
        *,
        pool: str | None,
        expected_ip: str | None = None,
        timeout: float = 600,
    ) -> Instance:
        """Attach by pool or detach an explicitly identified address with pool=None."""
        vm = self._checked_vm(instance_id)
        if (
            not vm.containers
            or len(vm.containers) != 1
            or vm.containers[0] <= 0
            or (vm.external_ip or None) != expected_ip
        ):
            raise ValidationError(
                "Verify the single container and current floating IP before changing it"
            )
        container = vm.containers[0]
        payload: dict[str, Any] = {}
        if pool is not None:
            if expected_ip or not pool.strip():
                raise ValidationError("Detach the previous address before requesting a named pool")
            code = floating_pool(self._http, pool, network_ids(vm)[0], containerId=container)
            payload["config"] = {"osExternalNetworkId": code}
            action = "attach"
        elif not expected_ip:
            return vm
        else:
            action = "detach"
        self._http.put(f"/containers/{container}/{action}-floating-ip", json=payload)
        return wait_for(
            lambda: self._checked_vm(instance_id),
            lambda item: bool(item.external_ip) == bool(pool),
            timeout=timeout,
            description=f"floating IP {action} on instance {instance_id}",
        )

    def security_group_ids(self, instance_id: int) -> List[int]:
        """Read effective group membership independently of provisioning config."""
        rows = self._http.get(f"/instances/{instance_id}/security-groups").get("securityGroups")
        if not isinstance(rows, list) or any(
            not isinstance(g, dict) or type(g.get("id")) is not int or g["id"] <= 0 for g in rows
        ):
            raise MTNCloudError("Incomplete security group membership")
        return [g["id"] for g in rows]

    def set_security_groups(
        self, instance_id: int, groups: Sequence[str | int], *, timeout: float = 300
    ) -> List[int]:
        """Replace custom security groups, retaining the project default and verifying effective IDs."""
        vm = self._checked_vm(instance_id)
        if not vm.cloud_id or not vm.project_id:
            raise ValidationError("Missing instance cloud or project")
        ids = SecurityGroupsResource(self._http).resolve_ids(
            groups, cloud_id=vm.cloud_id, resource_pool_id=vm.project_id, include_default=True
        )
        if set(self.security_group_ids(instance_id)) != set(ids):
            self._http.post(
                f"/instances/{instance_id}/security-groups", json={"securityGroupIds": ids}
            )
            return wait_for(
                lambda: self.security_group_ids(instance_id),
                lambda got: set(got) == set(ids),
                timeout=timeout,
                description=f"security groups of instance {instance_id}",
            )
        return ids

    def _details(self, instance_id: int) -> tuple[Instance, dict[str, Any]]:
        row = self._http.get(
            f"/instances/{instance_id}", params={"details": "true"}, sensitive=True
        ).get("instance", {})
        vm = self._parse_item(row)
        details = row.get("containerDetails") or []
        if vm.id != instance_id or len(details) > 1 or len(vm.containers or []) > 1:
            raise MTNCloudError("Expected a single server on the selected VM")
        return vm, (details[0].get("server") or {}) if details else {}

    def observe_agent(self, instance_id: int) -> AgentObservation:
        """Return reported installation evidence. Power state alone is insufficient."""
        vm, server = self._details(instance_id)

        def observe(row: dict[str, Any], source: str) -> AgentObservation:
            installed = row.get("agentInstalled")
            status = (
                "installed"
                if installed in (True, "true", "on")
                else "not_installed"
                if installed in (False, "false", "off")
                else "unverified"
            )
            return AgentObservation(
                status=status,
                source=source,
                version=row.get("agentVersion"),
                last_update=row.get("lastAgentUpdate"),
            )

        result = observe(server, "instance")
        if result.status != "unverified":
            return result
        if (vm.config or {}).get("noAgent") in (True, "true", "on"):
            return AgentObservation(status="not_requested")
        try:
            if vm.containers:
                cid = vm.containers[0]
                data = self._http.get(f"/containers/{cid}", sensitive=True).get("container", {})
                if (
                    data.get("id") != cid
                    or (data.get("instance") or {}).get("id", instance_id) != instance_id
                ):
                    raise MTNCloudError("Unexpected container identity")
                nested = data.get("server") or {}
                if server.get("id") and nested.get("id") and nested["id"] != server["id"]:
                    raise MTNCloudError("Unexpected server identity")
                result = observe(nested, "container")
                if result.status != "unverified":
                    return result
                server = nested or server
            if server.get("id"):
                sid = server["id"]
                detail = self._http.get(f"/servers/{sid}", sensitive=True).get("server", {})
                if detail.get("id") != sid:
                    raise MTNCloudError("Unexpected server identity")
                return observe(detail, "server")
        except ForbiddenError:
            return AgentObservation(status="restricted")
        except NotFoundError:
            return result
        return result

    def update_attachments(
        self,
        instance_id: int,
        *,
        add_network_ids: Sequence[int] = (),
        add_disks: dict[str, int] | None = None,
        grow_disks: dict[str, int] | None = None,
        timeout: float = 900,
    ) -> Instance:
        """Add NICs or data disks, or grow named data disks. Sizes are whole GiB."""
        vm, server = self._details(instance_id)
        body = attachment_payload(
            self._http, vm, server, list(add_network_ids), add_disks or {}, grow_disks or {}
        )
        desired_nics = network_ids(vm) + list(add_network_ids)
        desired_disks = {d["name"]: d["size"] for d in body["volumes"]}
        self._http.put(f"/instances/{instance_id}/resize", json=body)

        def ready(current: Instance) -> bool:
            if (
                not current.is_running
                or not current.plan
                or not vm.plan
                or current.plan.id != vm.plan.id
            ):
                return False
            actual = network_ids(current)
            return (
                actual[0] == desired_nics[0]
                and sorted(actual[1:]) == sorted(desired_nics[1:])
                and len(current.volumes) == len(desired_disks)
                and {d.get("name"): d.get("size") for d in current.volumes} == desired_disks
            )

        return wait_for(
            lambda: self._checked_vm(instance_id),
            ready,
            timeout=timeout,
            description=f"attachments on instance {instance_id}",
        )
