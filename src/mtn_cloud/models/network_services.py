"""DNS domains, IPv4 pool requests and network peering membership."""

from __future__ import annotations

from ipaddress import IPv4Address, IPv4Network
from typing import Any, Literal

from pydantic import Field, model_validator

from mtn_cloud.models.base import BaseModel, Resource


class NetworkDomain(Resource):
    """DNS domain metadata. Controller passwords are write-only."""

    fqdn: str | None = None
    description: str | None = None
    visibility: str | None = None
    active: bool | None = None
    public_zone: bool | None = Field(None, alias="publicZone")
    domain_controller: bool | None = Field(None, alias="domainController")
    domain_username: str | None = Field(None, alias="domainUsername")


class NetworkDomainSettings(BaseModel):
    """Settings to send on creation or modification. Omit unchanged fields."""

    name: str | None = Field(None, min_length=1)
    fqdn: str | None = None
    description: str | None = None
    visibility: Literal["public", "private"] | None = None
    active: bool | None = None
    public_zone: bool | None = Field(None, alias="publicZone")
    domain_controller: bool | None = Field(None, alias="domainController")
    domain_username: str | None = Field(None, alias="domainUsername")


class IPRange(BaseModel):
    """Inclusive IPv4 address interval."""

    start_address: IPv4Address = Field(alias="startAddress")
    end_address: IPv4Address = Field(alias="endAddress")

    @model_validator(mode="after")
    def _ordered(self) -> IPRange:
        if self.end_address < self.start_address:
            raise ValueError("IP range must end at or after the starting address.")
        return self


class IPPoolSettings(BaseModel):
    """Full desired configuration for a Morpheus IPv4 address pool."""

    name: str = Field(min_length=1)
    ip_ranges: list[IPRange] = Field(alias="ipRanges", min_length=1)
    gateway: IPv4Address | None = None
    netmask: str | None = None
    dns_domain: str | None = Field(None, alias="dnsDomain")
    dns_servers: list[IPv4Address] | None = Field(None, alias="dnsServers")

    @model_validator(mode="after")
    def _check_ranges(self) -> IPPoolSettings:
        if self.netmask is not None:
            IPv4Network(f"0.0.0.0/{self.netmask}")
        ordered = sorted(self.ip_ranges, key=lambda r: r.start_address)
        for left, right in zip(ordered, ordered[1:], strict=False):
            if left.end_address >= right.start_address:
                raise ValueError("Pool ranges overlap.")
        return self

    def to_api_payload(self) -> dict[str, Any]:
        fields = self.model_dump(mode="json", by_alias=True, exclude_none=True)
        return {"networkPool": {"type": "morpheus", **fields}}


class NetworkPeering(BaseModel):
    """Observed peering membership. Labels don't expose topology or the hub."""

    name: str
    router_ids: list[int]
    network_ids: list[int]
