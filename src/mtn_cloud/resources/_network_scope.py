"""Project selection for networking resources and tenant-wide inventories."""

from __future__ import annotations

from mtn_cloud.http import HTTPClient
from mtn_cloud.models.resource_pool import Project
from mtn_cloud.resources._defaults import scope_defaults
from mtn_cloud.resources._managed import positive_id
from mtn_cloud.resources.projects import ProjectsResource


def project_scope(
    http: HTTPClient,
    *,
    group: str | int | None = None,
    cloud_id: int | None = None,
    resource_pool: str | int | None = None,
) -> Project:
    """Require a group and one resolvable project, using configured defaults if omitted."""
    scope = scope_defaults(http, group=group, cloud_id=cloud_id, resource_pool=resource_pool)
    if scope.group is None or scope.resource_pool is None:
        raise ValueError("Specify group and resource_pool or configure client defaults.")
    return ProjectsResource(http).get(
        scope.resource_pool, group=scope.group, cloud_id=scope.cloud_id
    )


def project_filter(
    http: HTTPClient,
    project_id: int | None,
    resource_pool: str | int | None,
    use_default_project: bool,
) -> tuple[int | None, int | None]:
    """Subnet and security group inventories use defaults only by explicit request."""
    if sum((project_id is not None, resource_pool is not None, use_default_project)) > 1:
        raise ValueError("Choose one project ID, resource_pool or use_default_project.")
    if project_id is not None:
        return positive_id(project_id), None
    if resource_pool is not None or use_default_project:
        selected = project_scope(http, resource_pool=resource_pool)
        return selected.id, selected.cloud_id
    return None, None
