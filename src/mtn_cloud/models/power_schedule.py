"""Weekly instance power schedules."""

from __future__ import annotations

import re
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, model_validator

from mtn_cloud.models.base import BaseModel, Resource

_DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
_TIME = r"(?:[01][0-9]|2[0-3]):[0-5][0-9]"


class PowerScheduleSettings(BaseModel):
    name: str = Field(min_length=1)
    timezone: str
    hours: dict[str, str]
    enabled: bool = False
    stop_only: bool = False
    description: str = ""

    @model_validator(mode="after")
    def _validate(self) -> PowerScheduleSettings:
        try:
            ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError:
            raise ValueError("Use an IANA time zone") from None
        for day, hours in self.hours.items():
            if day not in _DAYS or not re.fullmatch(f"{_TIME}-(?:{_TIME}|24:00)", hours):
                raise ValueError("Use lowercase weekdays and HH:MM-HH:MM")
            start, end = hours.split("-")
            if hours == "00:00-24:00" or start >= end and hours != "00:00-00:00":
                raise ValueError("Omit all-day windows. Use increasing times or 00:00-00:00")
        return self

    def to_api_payload(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "enabled": self.enabled,
            "scheduleType": "power off" if self.stop_only else "power",
            "scheduleTimezone": self.timezone,
        }
        for day in _DAYS:
            for suffix, value in zip(
                ("On", "Off"), self.hours.get(day, "00:00-24:00").split("-"), strict=True
            ):
                body[day + suffix] = int(value[:2])
                body[day + suffix + "Time"] = value
        return {"schedule": body}


class PowerSchedule(Resource):
    timezone: str = Field(alias="scheduleTimezone")
    enabled: bool
    description: str | None = None
    hours: dict[str, str]
    stop_only: bool

    @model_validator(mode="before")
    @classmethod
    def _read(cls, row: Any) -> Any:
        if not isinstance(row, dict) or "hours" in row:
            return row
        if row.get("scheduleType") not in ("power", "power off"):
            raise ValueError("Unsupported power schedule type")
        hours = {}
        for day in _DAYS:
            window = f"{row.get(day + 'OnTime')}-{row.get(day + 'OffTime')}"
            if window != "00:00-24:00":
                hours[day] = window
        return {**row, "hours": hours, "stop_only": row["scheduleType"] == "power off"}
