"""TLS certificate inventory and verified key uploads."""

from __future__ import annotations

import os
import re
import warnings
from datetime import datetime, timezone
from importlib import import_module
from ipaddress import ip_address

from pydantic import SecretStr

from mtn_cloud.exceptions import MTNCloudError, NotFoundError
from mtn_cloud.models.load_balancer import SSLCertificate
from mtn_cloud.resources._managed import ManagedResource, secret


def _verify(domain: str, leaf: str, key: str, chain: str) -> str:
    """Check public identity and validity and ensure the key matches before uploading."""
    try:
        x509 = import_module("cryptography.x509")
        serialization = import_module("cryptography.hazmat.primitives.serialization")
        hashes = import_module("cryptography.hazmat.primitives.hashes")
    except ImportError:
        raise ImportError("Install mtn-cloud[crypto] to upload certificates.") from None
    if not domain or "*" in domain or "PRIVATE KEY" in leaf + chain:
        raise ValueError(
            "Use a concrete host name and only public certificates in the leaf and chain."
        )
    try:
        (cert,) = x509.load_pem_x509_certificates(leaf.encode())
        if chain:
            x509.load_pem_x509_certificates(chain.encode())
        pair = serialization.load_pem_private_key(key.encode(), password=None)
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except (ValueError, TypeError, x509.ExtensionNotFound):
        raise ValueError("Check leaf, DNS names, chain and unencrypted PEM key.") from None
    encoding = serialization.Encoding.DER
    fmt = serialization.PublicFormat.SubjectPublicKeyInfo
    if pair.public_key().public_bytes(encoding, fmt) != cert.public_key().public_bytes(
        encoding, fmt
    ):
        raise ValueError("The private key does not match the certificate.")
    now = datetime.now(timezone.utc)
    if not cert.not_valid_before_utc <= now < cert.not_valid_after_utc:
        raise ValueError("The certificate is outside its validity period.")
    try:
        address = ip_address(domain)
    except ValueError:
        host = domain.rstrip(".").encode("idna").decode("ascii").lower()
        names = {name.lower() for name in san.get_values_for_type(x509.DNSName)}
        valid = host in names or (host.count(".") >= 2 and "*." + host.split(".", 1)[1] in names)
    else:
        valid = address in san.get_values_for_type(x509.IPAddress)
    if not valid:
        raise ValueError("The certificate does not cover the requested domain.")
    return str(cert.fingerprint(hashes.SHA256()).hex())


class SSLCertificatesResource(ManagedResource[SSLCertificate]):
    """Read, upload and rotate internal certificates over verified HTTPS."""

    _sensitive = True
    _path, _list_key, _item_key = "/certificates", "certificates", "certificate"
    _model, _name = SSLCertificate, "SSL certificate"

    def discover(self, *, name: str | None = None) -> list[SSLCertificate]:
        """Read all pages, optionally matching an exact, case-sensitive name."""
        return sorted(self.iter_all(exact_name=name), key=lambda row: row.id)

    def create(
        self,
        name: str,
        *,
        domain_name: str,
        certificate_pem: str,
        private_key: str | SecretStr | None = None,
        private_key_env: str | None = None,
        chain_pem: str = "",
    ) -> SSLCertificate:
        """Upload one verified leaf certificate, its matching key and optional chain."""
        return self._save(
            None, name, domain_name, certificate_pem, private_key, private_key_env, chain_pem
        )

    def update(
        self,
        certificate_id: int,
        *,
        name: str,
        domain_name: str,
        certificate_pem: str,
        private_key: str | SecretStr | None = None,
        private_key_env: str | None = None,
        chain_pem: str = "",
    ) -> SSLCertificate:
        """Rotate a certificate when its internal type and fingerprint are observable."""
        existing = self.get(certificate_id)
        if existing.type_code != "internal" or not re.fullmatch(
            r"[0-9a-fA-F]{64}", (existing.fingerprint or "").replace(":", "")
        ):
            raise ValueError(
                "Rotation requires an internal certificate with a SHA-256 fingerprint."
            )
        return self._save(
            certificate_id,
            name,
            domain_name,
            certificate_pem,
            private_key,
            private_key_env,
            chain_pem,
        )

    def _save(
        self,
        certificate_id: int | None,
        name: str,
        domain: str,
        leaf: str,
        key: str | SecretStr | None,
        private_key_env: str | None,
        chain: str,
    ) -> SSLCertificate:
        self._http.require_verified_https()
        if not name.strip():
            raise ValueError("Specify a certificate name.")
        if private_key_env is not None:
            if key is not None or not re.fullmatch(r"MTN_CLOUD_TLS_[A-Za-z0-9_]+", private_key_env):
                raise ValueError("Use private_key or one MTN_CLOUD_TLS_ environment variable.")
            key = os.environ.get(private_key_env)
        if not key:
            raise ValueError(
                "Provide a private key or a populated MTN_CLOUD_TLS_ environment variable."
            )
        private = secret(key)
        fingerprint = _verify(domain, leaf, private, chain)
        fields = {"name": name, "domainName": domain, "certFile": leaf, "keyFile": private}
        if certificate_id is None:
            saved = self._add(
                {
                    **fields,
                    "type": "internal",
                    "wildcard": False,
                    "description": "",
                    **({"chainFile": chain} if chain else {}),
                }
            )
        else:
            saved = self._change(certificate_id, {**fields, "chainFile": chain})
        result = self.get(saved.id)
        if result.name != name or result.domain_name != domain or result.type_code != "internal":
            raise MTNCloudError(f"Certificate {saved.id} metadata did not match after upload.")
        if result.fingerprint or certificate_id is not None:
            if (result.fingerprint or "").replace(":", "").lower() != fingerprint:
                raise MTNCloudError(
                    f"Verify the installed certificate {saved.id}. Fingerprint mismatch."
                )
        else:
            warnings.warn(
                "MTN omitted the certificate fingerprint. Check the serving endpoint.", stacklevel=3
            )
        return result

    def delete(self, resource_id: int, *, expected_name: str | None = None) -> bool:
        """Check the recorded certificate identity before deleting and confirm removal."""
        try:
            cert = self.get(resource_id)
        except NotFoundError:
            return True
        if (
            cert.type_code != "internal"
            or not cert.name
            or (expected_name is not None and cert.name != expected_name)
        ):
            raise MTNCloudError("Cannot verify internal certificate identity.")
        super().delete(resource_id)
        if self.exists(resource_id):
            raise MTNCloudError(f"Certificate {resource_id} deletion unconfirmed.")
        return True
