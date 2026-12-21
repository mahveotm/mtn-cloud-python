"""Configuration models and defaults for MTN Cloud SDK."""

from pathlib import Path

from pydantic import Field, PositiveInt, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from mtn_cloud._version import __version__
from mtn_cloud.models.recovery import RecoveryPolicy
from mtn_cloud.placement import PlacementPolicy, https_origin

DEFAULT_USER_AGENT = f"mtn-cloud-python/{__version__}"


class MTNCloudConfig(BaseSettings):
    """
    Configuration for the MTN Cloud SDK.

    Configuration can be provided via:
    1. Constructor arguments
    2. Environment variables (prefixed with MTN_CLOUD_)
    3. Default values

    Example:
        # From environment: MTN_CLOUD_TOKEN=xxx
        config = MTNCloudConfig()

        # Explicit configuration
        config = MTNCloudConfig(
            token="your-token",
            timeout=60,
        )

    Environment Variables:
        MTN_CLOUD_TOKEN: API access token
        MTN_CLOUD_TOKEN_FILE: Path to a rotating bearer token
        MTN_CLOUD_URL: API base URL
        MTN_CLOUD_TIMEOUT: Request timeout in seconds
        MTN_CLOUD_MAX_RETRIES: Maximum retry attempts
        MTN_CLOUD_RETRY_DELAY: Base retry backoff factor
        MTN_CLOUD_VERIFY_SSL: Enable/disable SSL verification
        MTN_CLOUD_USER_AGENT: Application identity appended to the SDK user agent
        MTN_CLOUD_DEBUG: Enable secret-redacted debug logging
    """

    model_config = SettingsConfigDict(
        env_prefix="MTN_CLOUD_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,
    )

    token: SecretStr | None = Field(
        default=None,
        description="MTN Cloud API access token",
    )

    username: str | None = Field(
        default=None,
        description="MTN Cloud username (alternative to token)",
    )

    password: SecretStr | None = Field(
        default=None,
        description="MTN Cloud password (use with username)",
    )

    url: str = Field(
        default="https://console.cloud.mtn.ng",
        description="MTN Cloud API base URL",
    )

    api_version: str = Field(
        default="v1",
        description="API version (not currently used, for future)",
    )

    timeout: float = Field(
        default=30.0,
        ge=1.0,
        le=300.0,
        description="Request timeout in seconds",
    )

    max_retries: int = Field(
        default=3,
        ge=0,
        le=10,
        description="Maximum number of retry attempts",
    )

    retry_delay: float = Field(
        default=1.0,
        ge=0.1,
        le=60.0,
        description="Base delay between retries (exponential backoff)",
    )

    verify_ssl: bool = Field(
        default=True,
        description="Verify SSL certificates",
    )

    user_agent: str = Field(
        default=DEFAULT_USER_AGENT,
        description="Application identity appended to the MTN-compatible SDK user agent",
    )

    debug: bool = Field(
        default=False,
        description="Enable debug logging",
    )

    token_file: Path | None = None
    group: str | PositiveInt | None = None
    cloud_id: PositiveInt | None = None
    resource_pool: str | PositiveInt | None = None
    project: str | PositiveInt | None = None
    availability_zone: str | None = None
    default_labels: tuple[str, ...] = ()
    default_tags: dict[str, str] = Field(default_factory=dict)
    placement_policy_file: Path | None = None
    placement_policy_sha256: str | None = None
    recovery_protection: tuple[RecoveryPolicy, ...] = ()
    expected_tenant_id: PositiveInt | None = None
    allowed_principal_ids: tuple[PositiveInt, ...] | None = None
    placement_policy: PlacementPolicy | None = None
    require_verified_catalog_price: bool = False

    @model_validator(mode="after")
    def _validate_access(self) -> "MTNCloudConfig":
        if self.token_file is not None and any(
            value is not None for value in (self.token, self.username, self.password)
        ):
            raise ValueError("token_file cannot be combined with other credentials")
        if self.project is not None and self.resource_pool is not None:
            raise ValueError("Specify only one of project and resource_pool")
        if (self.placement_policy_file is None) != (self.placement_policy_sha256 is None):
            raise ValueError(
                "placement_policy_file and placement_policy_sha256 must be supplied together"
            )
        if self.placement_policy_file is not None and self.placement_policy_sha256 is not None:
            if self.placement_policy is not None:
                raise ValueError("Specify a placement policy object or its file and digest")
            self.placement_policy = PlacementPolicy.load(
                self.placement_policy_file, sha256=self.placement_policy_sha256
            )
        targets = [policy.instance_id for policy in self.recovery_protection]
        if len(set(targets)) != len(targets):
            raise ValueError("Configure only one recovery policy per instance")
        ids = self.allowed_principal_ids
        if ids is not None and (not ids or len(set(ids)) != len(ids)):
            raise ValueError("allowed_principal_ids must contain distinct positive user IDs")
        if self.placement_policy:
            self.placement_policy.check(self.url)
            if self.expected_tenant_id not in (None, self.placement_policy.tenant_id):
                raise ValueError("Placement policy conflicts with expected tenant")
            self.expected_tenant_id = self.placement_policy.tenant_id
        if self.expected_tenant_id or ids:
            https_origin(self.url)
            if not self.verify_ssl:
                raise ValueError("Identity checks require verified HTTPS")
        return self

    @field_validator("group", "resource_pool", "project", "availability_zone")
    @classmethod
    def _nonempty_scope(cls, value: str | int | None) -> str | int | None:
        if isinstance(value, str) and not value.strip():
            raise ValueError("Default scope cannot be blank")
        return value

    def effective_labels(self, labels: list[str] | None = None) -> list[str]:
        """Union client and resource labels, preserving their first occurrence."""
        return list(
            dict.fromkeys(label for label in (*self.default_labels, *(labels or ())) if label)
        )

    def effective_tags(self, tags: dict[str, str] | None = None) -> dict[str, str]:
        """Merge tags without mutating the caller or the client configuration."""
        return {**self.default_tags, **(tags or {})}

    @field_validator("url")
    @classmethod
    def validate_url(cls, v: str) -> str:
        """Ensure URL doesn't have trailing slash."""
        return v.rstrip("/")

    @field_validator("user_agent")
    @classmethod
    def normalize_user_agent(cls, value: str) -> str:
        """Preserve the SDK identity required by MTN's API edge."""
        normalized = value.strip()
        if not normalized:
            raise ValueError("user_agent cannot be empty")
        if "\r" in normalized or "\n" in normalized:
            raise ValueError("user_agent cannot contain line breaks")
        if DEFAULT_USER_AGENT in normalized:
            return normalized
        return f"{DEFAULT_USER_AGENT} {normalized}"

    @property
    def api_url(self) -> str:
        """Get the full API URL."""
        return f"{self.url}/api"

    @property
    def has_credentials(self) -> bool:
        """Check if any authentication credentials are configured."""
        return bool(self.token_file or self.token or (self.username and self.password))

    def get_token_value(self) -> str | None:
        """Return the token for the HTTP transport without exposing it in reprs."""
        return self.token.get_secret_value() if self.token is not None else None

    def get_password_value(self) -> str | None:
        """Return the password for the authentication transport."""
        return self.password.get_secret_value() if self.password is not None else None

    def get_auth_method(self) -> str:
        """Determine the authentication method to use."""
        if self.token_file is not None:
            return "token_file"
        if self.token:
            return "token"
        elif self.username and self.password:
            return "credentials"
        return "none"
