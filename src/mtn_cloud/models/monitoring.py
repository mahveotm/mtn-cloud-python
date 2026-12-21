"""Monitoring status, group membership and notification metadata."""

from datetime import datetime
from typing import Any

from pydantic import Field, field_validator

from mtn_cloud.models.base import BaseModel, Resource


def _ref_ids(value: Any) -> Any:
    # A single MTN response may contain both numeric and object references.
    if isinstance(value, (list, tuple)):
        return [ref.get("id") if isinstance(ref, dict) else ref for ref in value]
    return value


class Contact(Resource):
    """Notification contact. Incoming webhook URLs are never retained."""

    email_address: str | None = Field(default=None, alias="emailAddress")
    sms_address: str | None = Field(default=None, alias="smsAddress")


class MonitoringCheckType(BaseModel):
    code: str
    name: str | None = None


class MonitoringCheck(Resource):
    """Observed check metadata and run timestamps. Config may contain secrets and is omitted."""

    check_type: MonitoringCheckType | None = Field(default=None, alias="checkType")
    description: str | None = None
    check_interval: int | None = Field(default=None, alias="checkInterval")
    in_uptime: bool | None = Field(default=None, alias="inUptime")
    active: bool | None = None
    severity: str | None = None
    last_check_status: str | None = Field(default=None, alias="lastCheckStatus")
    last_run_date: datetime | None = Field(default=None, alias="lastRunDate")
    last_success_date: datetime | None = Field(default=None, alias="lastSuccessDate")
    next_run_date: datetime | None = Field(default=None, alias="nextRunDate")


class MonitoringGroup(Resource):
    """Group of checks with a minimum healthy count."""

    description: str | None = None
    min_happy: int | None = Field(default=None, alias="minHappy")
    in_uptime: bool | None = Field(default=None, alias="inUptime")
    active: bool | None = None
    severity: str | None = None
    check_ids: list[int] | None = Field(default=None, alias="checks")

    _normalize_ids = field_validator("check_ids", mode="before")(_ref_ids)


class MonitoringAlert(Resource):
    """Notification rule and observed memberships."""

    min_severity: str | None = Field(default=None, alias="minSeverity")
    all_checks: bool | None = Field(default=None, alias="allChecks")
    check_ids: list[int] | None = Field(default=None, alias="checks")
    group_ids: list[int] | None = Field(default=None, alias="groups")
    app_ids: list[int] | None = Field(default=None, alias="apps")
    contact_ids: list[int] | None = Field(default=None, alias="contacts")

    _normalize_ids = field_validator(
        "check_ids", "group_ids", "app_ids", "contact_ids", mode="before"
    )(_ref_ids)
