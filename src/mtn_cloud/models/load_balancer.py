"""MTN Octavia network-editor snapshots and public certificate metadata."""

from __future__ import annotations

from pydantic import AliasChoices, AliasPath, Field

from mtn_cloud.models.base import BaseModel, Resource


class SSLCertificate(Resource):
    """Certificate inventory excludes private key material and upload payloads."""

    domain_name: str | None = Field(None, alias="domainName")
    fingerprint: str | None = None
    type_code: str | None = Field(
        None, validation_alias=AliasChoices(AliasPath("type", "code"), "type")
    )


class LoadBalancerIPPool(BaseModel):
    """External address pool offered for a network's load balancers."""

    id: str = Field(min_length=1, validation_alias=AliasChoices("externalId", "externalID"))
    name: str = Field(min_length=1)


class _Component(BaseModel):
    id: str = Field(min_length=1)
    name: str | None = None
    provisioning_status: str | None = None
    operating_status: str | None = None
    enabled: bool | None = Field(None, alias="admin_state_up")
    tags: list[str] | None = None


class LoadBalancerMember(_Component):
    """A backend instance address. Zero weight and disabled are explicit states."""

    address: str | None = None
    port: int | None = Field(None, alias="protocol_port")
    weight: int | None = None
    backup: bool | None = None


class LoadBalancerHealthMonitor(_Component):
    type: str | None = None
    delay: int | None = None
    timeout: int | None = None
    max_retries: int | None = None


class LoadBalancerPool(_Component):
    protocol: str | None = None
    algorithm: str | None = Field(None, alias="lb_algorithm")
    members: list[LoadBalancerMember] | None = None
    listeners: list[_Component] | None = None
    health_monitor: LoadBalancerHealthMonitor | None = Field(None, alias="healthmonitor")

    @property
    def monitor_known(self) -> bool:
        """MTN omits healthmonitor on expanded pools after removal."""
        return "health_monitor" in self.model_fields_set or bool(
            self.provisioning_status == "ACTIVE"
            and self.enabled is not None
            and self.members is not None
            and self.listeners is not None
            and self.protocol
            and self.algorithm
        )


class LoadBalancerCondition(BaseModel):
    type: str
    compare_type: str
    value: str
    enabled: bool = Field(alias="admin_state_up")
    invert: bool = False


class LoadBalancerPolicy(_Component):
    action: str | None = None
    position: int | None = None
    redirect_pool_id: str | None = None
    redirect_url: str | None = None
    rules: list[LoadBalancerCondition] | None = Field(None, alias="rules_expanded")
    rules_error: str | None = Field(None, repr=False, exclude=True)


class LoadBalancerListener(_Component):
    protocol: str | None = None
    port: int | None = Field(None, alias="protocol_port")
    default_pool_id: str | None = None
    tls_certificate_ref: str | None = Field(None, alias="default_tls_container_ref")
    policies: list[LoadBalancerPolicy] | None = Field(None, alias="l7policies_expanded")
    policy_error: str | None = Field(None, alias="l7policies_error", repr=False, exclude=True)


class LoadBalancer(_Component):
    """A snapshot. Missing collections mean MTN has not confirmed their contents."""

    vip_address: str | None = None
    vip_subnet_id: str | None = None
    listeners: list[LoadBalancerListener] | None = None
    pools: list[LoadBalancerPool] | None = None
