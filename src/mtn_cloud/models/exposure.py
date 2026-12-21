"""Approved firewall flows and observations from the tenant's console."""

from __future__ import annotations

import re
from ipaddress import IPv6Address, ip_network
from typing import Literal

from pydantic import ConfigDict, Field, model_validator

from mtn_cloud.models.base import BaseModel


class ExposurePermit(BaseModel):
    """One allowed remote prefix and destination port interval."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=False)
    protocol: Literal["tcp", "udp", "icmp", "any"]
    cidr: str
    ports: str | None = None

    @property
    def _bounds(self) -> tuple[int, int]:
        if self.ports is None:
            return (0, 0)
        low, _, high = self.ports.partition("-")
        return int(low), int(high or low)

    @model_validator(mode="after")
    def _validate_flow(self) -> ExposurePermit:
        network = ip_network(self.cidr)
        address = network.network_address
        if str(network) != self.cidr or (
            isinstance(address, IPv6Address) and (address.ipv4_mapped or address.scope_id)
        ):
            raise ValueError("Use a canonical IPv4 or IPv6 CIDR.")
        if self.protocol in ("tcp", "udp"):
            if not self.ports or not re.fullmatch("[1-9][0-9]{0,4}(-[1-9][0-9]{0,4})?", self.ports):
                raise ValueError("Specify one destination port or an ascending range.")
            low, high = self._bounds
            if not low <= high <= 65535:
                raise ValueError("Expected port bounds within 1-65535.")
        elif self.ports is not None:
            raise ValueError("Omit ports for ICMP or any protocol.")
        return self

    def covers(self, observed: ExposurePermit) -> bool:
        """A single approval must cover the entire observed flow."""
        allowed, actual = ip_network(self.cidr), ip_network(observed.cidr)
        if actual.prefixlen < allowed.prefixlen or actual.network_address not in allowed:
            return False
        lo, hi = self._bounds
        return self.protocol == "any" or (
            self.protocol == observed.protocol
            and lo <= observed._bounds[0]
            and hi >= observed._bounds[1]
        )


class ExposureObservation(BaseModel):
    group_id: int
    rule_id: int
    result: Literal["permitted", "unexpected", "disabled", "unresolved"]
    direction: Literal["ingress", "egress"] | None = None
    cidr: str | None = None
    protocol: str | None = None
    ports: str | None = None


class InstanceExposure(BaseModel):
    """Policy violations and incomplete evidence are independent findings."""

    instance_id: int
    project_id: int
    tenant_id: int
    group_ids: list[int] = Field(default_factory=list)
    default_group_id: int | None = None
    firewall_enabled: bool | None = None
    has_public_ip: bool = False
    rules: list[ExposureObservation] = Field(default_factory=list)
    violations: list[str] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)

    @property
    def complete(self) -> bool:
        return not self.unresolved

    @property
    def unexpected_permits(self) -> list[ExposureObservation]:
        return [rule for rule in self.rules if rule.result == "unexpected"]
