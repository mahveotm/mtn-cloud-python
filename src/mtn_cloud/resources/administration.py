"""Reporting budgets, deployment environments, autoscaling thresholds and runbooks."""

from __future__ import annotations

import math
from typing import Any

from pydantic import TypeAdapter
from pydantic.alias_generators import to_camel
from typing_extensions import TypedDict, Unpack

from mtn_cloud.exceptions import NotFoundError
from mtn_cloud.models.administration import Budget, Environment, ScaleThreshold, WikiPage
from mtn_cloud.resources._managed import ManagedResource, fields, positive_id


def _budget(
    name: str | None,
    interval: str | None,
    costs: list[float] | None,
    scope: str | None,
    scope_id: int | None,
    enabled: bool | None,
    description: str | None,
    year: str | int | None,
    timezone: str | None,
    rollover: bool | None,
) -> dict[str, Any]:
    body = fields(
        name=name,
        scope=scope,
        enabled=enabled,
        description=description,
        year=str(year) if year is not None else None,
        timezone=timezone,
        rollover=rollover,
    )
    if scope not in {None, "account", "user", "group", "cloud"}:
        raise ValueError("Unknown budget scope.")
    if scope in {"group", "cloud", "user"}:
        if scope_id is None:
            raise ValueError("Provide scope_id for this budget scope.")
        body[f"scope{scope.title()}Id"] = positive_id(scope_id)
    elif scope_id is not None:
        raise ValueError("Provide a group, cloud or user scope with scope_id.")
    if interval is not None or costs is not None:
        counts = {"month": 12, "quarter": 4, "year": 1}
        if interval is None or costs is None or counts.get(interval) != len(costs):
            raise ValueError(
                "Provide 12 monthly, 4 quarterly or 1 yearly cost with the matching interval."
            )
        if any(type(c) not in {float, int} or not math.isfinite(c) or c < 0 for c in costs):
            raise ValueError("Budget amounts must be finite and nonnegative.")
        body.update(period="year", interval=interval, costs=costs)
    return body


class BudgetsResource(ManagedResource[Budget]):
    """Annual budget reports. MTN selects the account currency."""

    _path, _item_key, _list_key = "/budgets", "budget", "budgets"
    _model, _name = Budget, "budget"

    def create(
        self,
        name: str,
        *,
        costs: list[float],
        interval: str = "year",
        scope: str = "account",
        scope_id: int | None = None,
        enabled: bool = True,
        description: str | None = None,
        year: str | int | None = None,
        timezone: str = "UTC",
        rollover: bool = False,
    ) -> Budget:
        return self._add(
            _budget(
                name,
                interval,
                costs,
                scope,
                scope_id,
                enabled,
                description,
                year,
                timezone,
                rollover,
            )
        )

    def update(
        self,
        budget_id: int,
        *,
        name: str | None = None,
        costs: list[float] | None = None,
        interval: str | None = None,
        scope: str | None = None,
        scope_id: int | None = None,
        enabled: bool | None = None,
        description: str | None = None,
        year: str | int | None = None,
        timezone: str | None = None,
        rollover: bool | None = None,
    ) -> Budget:
        """Replace interval and costs together, or update metadata alone."""
        return self._change(
            budget_id,
            _budget(
                name,
                interval,
                costs,
                scope,
                scope_id,
                enabled,
                description,
                year,
                timezone,
                rollover,
            ),
        )


def _environment(
    name: str | None,
    description: str | None,
    code: str | None,
    visibility: str | None,
    active: bool | None,
) -> dict[str, Any]:
    if visibility not in {None, "private", "public"}:
        raise ValueError("Environment visibility must be private or public.")
    return fields(
        name=name, description=description, code=code, visibility=visibility, active=active
    )


class EnvironmentsResource(ManagedResource[Environment]):
    """Deployment environments."""

    _path, _item_key, _list_key = "/environments", "environment", "environments"
    _model, _name = Environment, "environment"

    def create(
        self,
        name: str,
        *,
        description: str | None = None,
        code: str | None = None,
        visibility: str = "private",
        active: bool = True,
    ) -> Environment:
        return self._add(_environment(name, description, code, visibility, active))

    def update(
        self,
        environment_id: int,
        *,
        name: str | None = None,
        description: str | None = None,
        code: str | None = None,
        visibility: str | None = None,
        active: bool | None = None,
    ) -> Environment:
        return self._change(
            environment_id, _environment(name, description, code, visibility, active)
        )


class ScaleOptions(TypedDict, total=False):
    """Autoscaling changes. Use percentages from 0 through 100."""

    auto_up: bool
    auto_down: bool
    min_count: int
    max_count: int
    scale_increment: int
    cpu_enabled: bool
    min_cpu: float
    max_cpu: float
    memory_enabled: bool
    min_memory: float
    max_memory: float
    disk_enabled: bool
    min_disk: float
    max_disk: float


_SCALE_OPTIONS = TypeAdapter(ScaleOptions)


def _scale(options: ScaleOptions) -> dict[str, Any]:
    values: dict[str, Any] = dict(
        _SCALE_OPTIONS.validate_python(options, strict=True, extra="forbid")
    )
    if values.get("scale_increment", 1) < 1:
        raise ValueError("scale_increment must be positive.")
    for metric in ("count", "cpu", "memory", "disk"):
        low, high = values.get(f"min_{metric}"), values.get(f"max_{metric}")
        for value in (low, high):
            if value is not None and (value < 0 or (metric != "count" and not 0 <= value <= 100)):
                raise ValueError(f"Invalid {metric} threshold.")
        if low is not None and high is not None and low > high:
            raise ValueError(f"Minimum {metric} cannot exceed maximum.")
    return {to_camel(key): value for key, value in values.items()}


class ScaleThresholdsResource(ManagedResource[ScaleThreshold]):
    """Create inactive rules by default and opt in to each scaling direction."""

    _path, _item_key, _list_key = "/scale-thresholds", "scaleThreshold", "scaleThresholds"
    _model, _name = ScaleThreshold, "scale threshold"

    def create(self, name: str, **options: Unpack[ScaleOptions]) -> ScaleThreshold:
        return self._add({"name": name, "autoUp": False, "autoDown": False, **_scale(options)})

    def update(
        self, threshold_id: int, *, name: str | None = None, **options: Unpack[ScaleOptions]
    ) -> ScaleThreshold:
        return self._change(threshold_id, fields(name=name) | _scale(options))


class WikiPagesResource(ManagedResource[WikiPage]):
    """Markdown documentation stored in the account wiki."""

    _path, _item_key, _list_key = "/wiki/pages", "page", "pages"
    _model, _name = WikiPage, "wiki page"
    _sensitive = True
    _accept_single_item_list = True

    def _parse_list(self, data: dict[str, Any]) -> list[WikiPage]:
        # The wiki API also uses {"page": {}} for a blank result.
        if "pages" not in data and data.get("page") == {}:
            return []
        return super()._parse_list(data)

    def get(self, resource_id: int) -> WikiPage:
        data = self._http.get(f"{self._path}/{positive_id(resource_id)}", sensitive=True)
        if data.get("page") == {}:
            raise NotFoundError(resource_type=self._name, resource_id=resource_id)
        return self._check_id(self._parse_item(data), resource_id)

    def create(self, name: str, *, content: str = "", category: str | None = None) -> WikiPage:
        return self._add(fields(name=name, category=category, content=content.removesuffix("\n")))

    def update(
        self,
        page_id: int,
        *,
        name: str | None = None,
        content: str | None = None,
        category: str | None = None,
    ) -> WikiPage:
        return self._change(
            page_id,
            fields(
                name=name,
                category=category,
                content=content.removesuffix("\n") if content is not None else None,
            ),
        )
