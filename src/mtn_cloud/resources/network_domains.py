"""DNS and Active Directory network domains."""

from __future__ import annotations

from typing import Literal

from pydantic import SecretStr

from mtn_cloud.exceptions import NotFoundError
from mtn_cloud.models.network_services import NetworkDomain, NetworkDomainSettings
from mtn_cloud.resources._managed import ManagedResource, secret


class NetworkDomainsResource(ManagedResource[NetworkDomain]):
    """Manage network domain settings and write-only controller credentials."""

    _sensitive = True
    _path = "/networks/domains"
    _model = NetworkDomain
    _name = "network domain"
    _list_key = "networkDomains"
    _item_key = "networkDomain"

    def get(self, resource_id: int) -> NetworkDomain:
        """Check shared-domain inventory when MTN hides the detail endpoint."""
        try:
            return super().get(resource_id)
        except NotFoundError:
            for item in self.iter_all():
                if item.id == resource_id:
                    return item
            raise

    def _write(
        self,
        domain_id: int | None,
        settings: NetworkDomainSettings,
        password: str | SecretStr | None,
    ) -> NetworkDomain:
        fields = settings.model_dump(by_alias=True, exclude_none=True)
        if password is not None:
            self._http.require_verified_https()
            fields["domainPassword"] = secret(password)
        if domain_id is None:
            return self._add(fields)
        return self._change(domain_id, fields)

    def create(
        self,
        name: str,
        *,
        fqdn: str | None = None,
        description: str | None = None,
        active: bool = True,
        visibility: Literal["public", "private"] = "private",
        public_zone: bool = False,
        domain_controller: bool = False,
        domain_username: str | None = None,
        domain_password: str | SecretStr | None = None,
    ) -> NetworkDomain:
        """Register a network domain."""
        settings = NetworkDomainSettings(
            name=name,
            fqdn=fqdn,
            description=description,
            active=active,
            visibility=visibility,
            public_zone=public_zone,
            domain_controller=domain_controller,
            domain_username=domain_username,
        )
        return self._write(None, settings, domain_password)

    def update(
        self,
        domain_id: int,
        *,
        name: str | None = None,
        fqdn: str | None = None,
        description: str | None = None,
        active: bool | None = None,
        visibility: Literal["public", "private"] | None = None,
        public_zone: bool | None = None,
        domain_controller: bool | None = None,
        domain_username: str | None = None,
        domain_password: str | SecretStr | None = None,
    ) -> NetworkDomain:
        """Change only the supplied settings."""
        settings = NetworkDomainSettings(
            name=name,
            fqdn=fqdn,
            description=description,
            active=active,
            visibility=visibility,
            public_zone=public_zone,
            domain_controller=domain_controller,
            domain_username=domain_username,
        )
        return self._write(domain_id, settings, domain_password)
