"""Policy and observations for external recovery evidence."""

from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import ConfigDict, Field

from mtn_cloud.models.base import BaseModel


class RecoveryPolicy(BaseModel):
    """The pinned source, verification key, independent review challenge and objectives."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    instance_id: int = Field(gt=0, strict=True)
    project_id: int = Field(gt=0, strict=True)
    backup_id: int = Field(gt=0, strict=True)
    review_id: str = Field(pattern=r"^[A-Za-z0-9_-]{16,128}$")
    evidence_public_key: str = Field(pattern=r"^[a-zA-Z0-9_-]{43}$")
    backup_record_file: Path
    drill_record_file: Path
    max_rpo_minutes: int = Field(ge=1, le=5256000)
    max_rto_minutes: int = Field(ge=1, le=5256000)
    max_drill_age_days: int = Field(ge=1, le=3650)


class RecoveryReadiness(BaseModel):
    ready: bool
    complete: bool
    backup_age_minutes: int
    observed_rpo_minutes: int
    observed_rto_minutes: int
    backup_consistent_at: datetime
    drill_validated_at: datetime
    evidence_source: Literal["signed_external"] = "signed_external"
    evidence_sha256: str
    violations: list[str]
    unresolved: list[str]
