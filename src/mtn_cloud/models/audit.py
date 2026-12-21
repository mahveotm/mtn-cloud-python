"""Read-only evidence for tenant access and activity reviews."""

from datetime import datetime
from typing import Literal

from mtn_cloud.models.base import BaseModel


class AccessReviewUser(BaseModel):
    """Visible account state. Missing evidence stays distinct from empty assignments."""

    user_id: int
    enabled: bool | None = None
    role_ids: list[int] | None = None
    feature_access: dict[str, str] | None = None


class AccessReview(BaseModel):
    """Completeness describes evidence availability. Inspect conflicts separately."""

    tenant_id: int
    users: list[AccessReviewUser]
    role_ids: list[int]
    coverage: Literal["visible_users", "expected_and_visible_users"]
    complete: bool
    conflicts: list[str]
    unresolved: list[str]
    evidence_sha256: str


class ActivityEvent(BaseModel):
    """Recognized event fields without names, messages or raw payloads."""

    id: str
    timestamp: datetime
    activity_type: str | None = None
    actor_id: int | None = None
    object_type: str | None = None
    object_id: int | None = None
    success: bool | None = None


class PrivilegedActivity(BaseModel):
    """Caller-visible events and optional reconciliation against external approvals."""

    tenant_id: int
    start: datetime
    end: datetime
    coverage: Literal["visible_activity"] = "visible_activity"
    complete: bool
    events: list[ActivityEvent]
    unresolved: list[str]
    unapproved_event_ids: list[str]
    missing_event_ids: list[str]
    evidence_sha256: str
