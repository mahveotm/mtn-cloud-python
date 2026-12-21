"""Public package exports for the MTN Cloud Python SDK."""

from mtn_cloud._version import __version__
from mtn_cloud.client import MTNCloud
from mtn_cloud.config import MTNCloudConfig
from mtn_cloud.exceptions import (
    AuthenticationError,
    ForbiddenError,
    MTNCloudError,
    NotFoundError,
    QuotaExceededError,
    RateLimitError,
    ResourceConflictError,
    ServerError,
    TimeoutError,
    ValidationError,
)
from mtn_cloud.placement import Placement, PlacementPolicy

__author__ = "Marvellous Osuolale"
__license__ = "MIT"
__all__ = [
    # Main client
    "MTNCloud",
    # Configuration
    "MTNCloudConfig",
    "Placement",
    "PlacementPolicy",
    # Exceptions
    "MTNCloudError",
    "AuthenticationError",
    "NotFoundError",
    "ValidationError",
    "RateLimitError",
    "ServerError",
    "ForbiddenError",
    "TimeoutError",
    "QuotaExceededError",
    "ResourceConflictError",
    "__version__",
]
