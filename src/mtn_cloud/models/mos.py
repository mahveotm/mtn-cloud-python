"""Non-secret evidence for a verified MTN Object Storage session."""

from pydantic import ConfigDict

from mtn_cloud.models.base import BaseModel


class MOSAccess(BaseModel):
    endpoint: str
    owner_sha256: str
    source: str
    buckets: list[str]

    @property
    def configured(self) -> bool:
        """A signed bucket inventory reported a storage owner."""
        return bool(self.owner_sha256)


class MOSObject(BaseModel):
    """An immutable comparison point for a dedicated object key."""

    model_config = ConfigDict(frozen=True, str_strip_whitespace=False)
    bucket: str
    key: str
    owner_sha256: str
    endpoint: str
    sha256: str
    etag: str
    size: int
