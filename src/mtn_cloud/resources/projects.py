"""Project discovery through MTN's tenant-visible resource pool options."""

from __future__ import annotations

import re
from builtins import list as builtin_list
from typing import TypeVar

from mtn_cloud.exceptions import MTNCloudError, NotFoundError
from mtn_cloud.http import HTTPClient
from mtn_cloud.models.group import Group
from mtn_cloud.models.resource_pool import Project, ResourcePool
from mtn_cloud.resources._defaults import scope_defaults
from mtn_cloud.resources.groups import GroupsResource

Pool = TypeVar("Pool", bound=ResourcePool)


def resolve_group(http: HTTPClient, group: str | int) -> Group:
    groups = GroupsResource(http)
    if isinstance(group, str):
        return groups.get_by_name(group)
    if type(group) is not int or group <= 0:
        raise ValueError("group must be a nonempty name or positive ID.")
    selected = groups.get(group)
    if selected.id != group:
        raise MTNCloudError("Group detail returned a different ID.")
    return selected


def resolve_cloud(group: Group, cloud_id: int | None) -> int:
    ids = group.cloud_ids
    if cloud_id is None:
        if len(ids) != 1:
            raise ValueError(
                f"Group {group.name!r} has {len(ids)} clouds; set cloud_id explicitly."
            )
        cloud_id = ids[0]
    if type(cloud_id) is not int or cloud_id <= 0 or cloud_id not in ids:
        raise ValueError(f"Cloud {cloud_id!r} is not attached to group {group.name!r}.")
    return cloud_id


def list_pools(
    http: HTTPClient, group_id: int, cloud_id: int, provision_type_code: str = "openstack"
) -> list[ResourcePool]:
    if any(type(i) is not int or i <= 0 for i in (group_id, cloud_id)):
        raise ValueError("group_id and cloud_id must be positive integers.")
    params: dict[str, str | int] = {"cloudId": cloud_id, "groupId": group_id}
    if provision_type_code:
        params["provisionTypeCode"] = provision_type_code
    response = http.get("/options/zonePools", params=params)
    options = response.get("data")
    if response.get("success") is False or not isinstance(options, list):
        raise MTNCloudError("Resource pool discovery did not return a valid options list.")
    pools = []
    seen_ids: set[int] = set()
    seen_codes: set[str] = set()
    for row in options:
        if not isinstance(row, dict):
            raise MTNCloudError("Invalid resource pool option.")
        if str(row.get("isGroup")).lower() in ("true", "on", "1"):
            continue
        if row.get("id") is None:
            if row.get("name") and not (row.get("value") or row.get("code")):
                continue  # Unselectable option heading.
            raise MTNCloudError("Resource pool option is missing its ID.")
        code = row.get("value") or row.get("code") or f"pool-{row['id']}"
        if str(code).isdecimal():
            code = f"pool-{code}"
        pool = ResourcePool.model_validate({**row, "value": code})
        if pool.id <= 0 or not pool.code or isinstance(row["id"], bool):
            raise MTNCloudError("Invalid resource pool ID or code.")
        if (
            pool.code.startswith("pool-")
            and pool.code[5:].isdigit()
            and pool.code != f"pool-{pool.id}"
        ):
            raise MTNCloudError("Resource pool code does not match its ID.")
        if pool.id in seen_ids or pool.code in seen_codes:
            raise MTNCloudError("Duplicate resource pool ID or code in project inventory.")
        seen_ids.add(pool.id)
        seen_codes.add(pool.code)
        pools.append(pool)
    return pools


def select_pool(pools: list[Pool], selector: str | int, *, name_only: bool = False) -> Pool:
    if isinstance(selector, str) and selector.strip():
        matches = [
            p
            for p in pools
            if p.name == selector or (not name_only and selector in (p.code, str(p.id)))
        ]
    elif type(selector) is int and selector > 0 and not name_only:
        matches = [p for p in pools if p.id == selector]
    else:
        raise ValueError("Select a project by nonempty name, code or positive ID.")
    if not matches:
        raise NotFoundError(
            resource_type="ResourcePool",
            resource_id=selector,
            message=f"Project {selector!r} not found in the selected scope.",
        )
    if len(matches) != 1:
        raise ValueError(f"Project {selector!r} is ambiguous; use its numeric ID.")
    return matches[0]


class ProjectsResource:
    """Read-only projects, each scoped to one group and cloud."""

    def __init__(self, http: HTTPClient) -> None:
        self._http = http

    def list(
        self,
        *,
        group: str | int | None = None,
        cloud_id: int | None = None,
        name_regex: str | None = None,
    ) -> builtin_list[Project]:
        """List projects in one cloud. Specify cloud_id for multi-cloud groups."""
        return self._projects(group, cloud_id, name_regex, all_clouds=False)

    def discover(
        self,
        *,
        group: str | int | None = None,
        cloud_id: int | None = None,
        name_regex: str | None = None,
    ) -> builtin_list[Project]:
        """Search every cloud in the group unless an explicit or default cloud is selected."""
        return self._projects(group, cloud_id, name_regex, all_clouds=True)

    def _projects(
        self,
        group: str | int | None,
        cloud_id: int | None,
        name_regex: str | None,
        *,
        all_clouds: bool,
    ) -> builtin_list[Project]:
        pattern = re.compile(name_regex) if name_regex is not None else None
        scope = scope_defaults(self._http, group=group, cloud_id=cloud_id)
        if scope.group is None:
            raise ValueError("Select a group for project discovery")
        site = resolve_group(self._http, scope.group)
        if all_clouds and scope.cloud_id is None and site.cloud_ids:
            zones = site.cloud_ids
        else:
            zones = [resolve_cloud(site, scope.cloud_id)]
        projects = [
            Project(**pool.model_dump(), group_id=site.id, cloud_id=zone)
            for zone in zones
            for pool in list_pools(self._http, site.id, zone)
            if pattern is None or pattern.search(pool.name or "")
        ]
        if all_clouds:
            projects.sort(key=lambda item: (item.name or "", item.id))
        return projects

    def get(
        self,
        project_id: int | str | None = None,
        *,
        group: str | int | None = None,
        cloud_id: int | None = None,
    ) -> Project:
        """Resolve a numeric ID, pool code or unique exact project name."""
        selector = scope_defaults(self._http, resource_pool=project_id).resource_pool
        if selector is None:
            raise ValueError("Select a project by name, code or ID")
        return select_pool(self.list(group=group, cloud_id=cloud_id), selector)

    def get_by_name(
        self, name: str, *, group: str | int | None = None, cloud_id: int | None = None
    ) -> Project:
        """Resolve a literal project name, even if it resembles a pool code."""
        return select_pool(self.list(group=group, cloud_id=cloud_id), name, name_only=True)
