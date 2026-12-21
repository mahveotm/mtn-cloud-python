"""Account budgets, deployment environments, autoscaling thresholds and wiki pages."""

from pydantic import AliasChoices, ConfigDict, Field

from mtn_cloud.models.base import Resource


class Budget(Resource):
    """Budget reporting in the account currency."""

    description: str | None = None
    enabled: bool | None = None
    scope: str | None = Field(default=None, validation_alias=AliasChoices("refScope", "scope"))
    scope_id: int | None = Field(default=None, alias="refId")
    period: str | None = None
    interval: str | None = None
    year: str | int | None = None
    timezone: str | None = None
    currency: str | None = None
    rollover: bool | None = None
    costs: list[float] | None = None
    total_cost: float | None = Field(default=None, alias="totalCost")
    over_limit: bool | None = Field(default=None, alias="overLimit")


class Environment(Resource):
    """A deployment environment available to the current account."""

    description: str | None = None
    code: str | None = None
    visibility: str | None = None
    active: bool | None = None


class ScaleThreshold(Resource):
    """Autoscaling bounds and triggers for CPU, memory and disk use."""

    auto_up: bool | None = Field(default=None, alias="autoUp")
    auto_down: bool | None = Field(default=None, alias="autoDown")
    min_count: int | None = Field(default=None, alias="minCount")
    max_count: int | None = Field(default=None, alias="maxCount")
    scale_increment: int | None = Field(default=None, alias="scaleIncrement")
    cpu_enabled: bool | None = Field(default=None, alias="cpuEnabled")
    min_cpu: float | None = Field(default=None, alias="minCpu")
    max_cpu: float | None = Field(default=None, alias="maxCpu")
    memory_enabled: bool | None = Field(default=None, alias="memoryEnabled")
    min_memory: float | None = Field(default=None, alias="minMemory")
    max_memory: float | None = Field(default=None, alias="maxMemory")
    disk_enabled: bool | None = Field(default=None, alias="diskEnabled")
    min_disk: float | None = Field(default=None, alias="minDisk")
    max_disk: float | None = Field(default=None, alias="maxDisk")


class WikiPage(Resource):
    """Markdown page. Preserve indentation and trailing whitespace returned by the API."""

    model_config = ConfigDict(str_strip_whitespace=False)
    category: str | None = None
    content: str | None = Field(default=None, repr=False)
