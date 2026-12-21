"""Placement review results without raw infrastructure or credential records."""

from datetime import datetime
from typing import Literal

from pydantic import Field

from mtn_cloud.models.base import BaseModel


class PlacementObservation(BaseModel):
    kind: str
    id: int
    status: Literal["covered", "unapproved", "unverified"]
    reason: str | None = None
    project_id: int | None = None
    group_id: int | None = None
    cloud_id: int | None = None
    approval_id: str | None = None
    evidence_ref: str | None = None
    owner: str | None = None
    network_ids: list[int] | None = None
    storage_origin: str | None = None


class PlacementReview(BaseModel):
    tenant_id: int
    expires_at: datetime
    observations: list[PlacementObservation]
    project_ids: list[int] = Field(default_factory=list)
    policy_sha256: str | None = None

    @property
    def exception_codes(self) -> list[str]:
        """Compact kind, ID and reason for each exception."""
        return [f"{row.kind}:{row.id}:{row.reason or row.status}" for row in self.exceptions]

    @property
    def complete(self) -> bool:
        """Whether every in-scope object could be evaluated."""
        return all(item.status != "unverified" for item in self.observations)

    @property
    def exceptions(self) -> list[PlacementObservation]:
        return [item for item in self.observations if item.status != "covered"]
