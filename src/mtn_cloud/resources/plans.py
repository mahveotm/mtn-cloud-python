"""Resource manager for MTN Cloud service plans."""

import re
from builtins import list as builtin_list
from typing import Any

from mtn_cloud.exceptions import ValidationError
from mtn_cloud.models.plan import ServicePlan
from mtn_cloud.resources._defaults import scope_defaults
from mtn_cloud.resources.base import BaseResource
from mtn_cloud.resources.instance_types import InstanceTypesResource
from mtn_cloud.resources.instances import InstancesResource
from mtn_cloud.resources.projects import list_pools, resolve_cloud, resolve_group, select_pool


class PlansResource(BaseResource[ServicePlan]):
    """
    Manage MTN Cloud service plans.

    Service plans define compute resources for instances.

    Example:
        # List plans
        plans = cloud.plans.list()

        # Get plan
        plan = cloud.plans.get(6923)

        # Find plan by cores/memory
        plan = cloud.plans.find(cores=2, memory_gb=4)
    """

    _path = "/service-plans"
    _model = ServicePlan
    _name = "service plan"
    _list_key = "servicePlans"
    _item_key = "servicePlan"

    def list(
        self,
        max_results: int | None = None,
        offset: int = 0,
        sort: str | None = None,
        direction: str | None = None,
        phrase: str | None = None,
        name: str | None = None,
        **filters: Any,
    ) -> list[ServicePlan]:
        """
        List service plans.

        Args:
            max_results: Maximum number of results
            offset: Pagination offset
            sort: Field to sort by
            direction: Sort direction ('asc' or 'desc')
            phrase: Search phrase
            name: Filter by name
            **filters: Additional filters

        Returns:
            List of service plans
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

    def get(self, plan_id: int) -> ServicePlan:
        """
        Get a service plan by ID.

        Args:
            plan_id: Service plan ID

        Returns:
            ServicePlan object

        Raises:
            NotFoundError: If plan not found
        """
        return super().get(plan_id)

    def get_by_name(self, name: str) -> ServicePlan:
        """
        Get a service plan by name.

        Args:
            name: Plan name

        Returns:
            ServicePlan object

        Raises:
            NotFoundError: If plan not found
        """
        return self._get_exact(name)

    def find(
        self,
        cores: int | None = None,
        memory_gb: float | None = None,
        storage_gb: float | None = None,
    ) -> ServicePlan | None:
        """
        Find a service plan matching the specified requirements.

        Args:
            cores: Minimum number of CPU cores
            memory_gb: Minimum memory in GB
            storage_gb: Minimum storage in GB

        Returns:
            Matching service plan or None
        """
        plans = self.list()

        for plan in plans:
            if cores and (plan.cores is None or plan.cores < cores):
                continue
            if memory_gb and (plan.memory_gb is None or plan.memory_gb < memory_gb):
                continue
            if storage_gb and (plan.storage_gb is None or plan.storage_gb < storage_gb):
                continue
            return plan

        return None

    def discover(
        self,
        *,
        type: str,
        group: str | int | None = None,
        cloud_id: int | None = None,
        resource_pool: str | int | None = None,
        name_regex: str | None = None,
    ) -> builtin_list[ServicePlan]:
        """List tenant-visible plans for an instance type and placement."""
        pattern = re.compile(name_regex) if name_regex is not None else None
        scope = self._context(type, group, cloud_id, resource_pool)
        rows = InstancesResource(self._http).list_service_plans(**scope)
        return sorted(
            (
                ServicePlan.model_validate(row)
                for row in rows
                if pattern is None or pattern.search(row.get("name") or "")
            ),
            key=lambda plan: (plan.name or "", plan.id),
        )

    def resolve(
        self,
        plan: str | int,
        *,
        type: str,
        group: str | int | None = None,
        cloud_id: int | None = None,
        resource_pool: str | int | None = None,
    ) -> ServicePlan:
        """Find one exact plan ID, code or name among the choices for provisioning."""
        scope = self._context(type, group, cloud_id, resource_pool)
        selected = InstancesResource(self._http)._resolve_plan(plan, **scope)
        return ServicePlan.model_validate(selected)

    def _context(
        self,
        type_code: str,
        group: str | int | None,
        cloud_id: int | None,
        resource_pool: str | int | None,
    ) -> dict[str, Any]:
        scope = scope_defaults(
            self._http, group=group, cloud_id=cloud_id, resource_pool=resource_pool
        )
        if scope.group is None:
            raise ValueError("A group is required for plan discovery")
        site = resolve_group(self._http, scope.group)
        zone = resolve_cloud(site, scope.cloud_id)
        layout = InstanceTypesResource(self._http).get_by_code(type_code).default_layout_id
        if layout is None:
            raise ValidationError(f"Instance type {type_code!r} has no available layout")
        code = None
        if scope.resource_pool is not None:
            code = select_pool(list_pools(self._http, site.id, zone), scope.resource_pool).code
        return {"zone_id": zone, "layout_id": layout, "group_id": site.id, "resource_pool_id": code}
