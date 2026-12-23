"""Verify real PEM input locally with ephemeral test keys."""

from datetime import datetime, timedelta, timezone
from ipaddress import ip_address

import pytest

from mtn_cloud.exceptions import MTNCloudError, NotFoundError


@pytest.fixture
def certificate():
    x509 = pytest.importorskip("cryptography.x509")
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.generate()
    now = datetime.now(timezone.utc)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "example.org")])
    san = x509.SubjectAlternativeName(
        [x509.DNSName("*.example.org"), x509.IPAddress(ip_address("192.0.2.1"))]
    )
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .serial_number(1)
        .not_valid_before(now - timedelta(hours=1))
        .not_valid_after(now + timedelta(hours=1))
        .public_key(key.public_key())
        .add_extension(san, critical=False)
        .sign(key, None)
    )
    pem = serialization.Encoding.PEM
    return (
        cert.public_bytes(pem).decode(),
        key.private_bytes(
            pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ).decode(),
        cert.fingerprint(hashes.SHA256()).hex(),
    )


def test_tls_upload_and_rotation_readback(sdk, certificate, mock_http, monkeypatch):
    leaf, key, digest = certificate
    api = sdk.ssl_certificates
    row = {
        "id": 1,
        "name": "web",
        "domainName": "app.example.org",
        "type": "internal",
        "fingerprint": digest,
    }
    mock_http.post.return_value = mock_http.put.return_value = {"certificate": {"id": 1}}
    mock_http.get.side_effect = [
        {"certificate": row},
        {"certificate": row},
        {"certificate": dict(row, domainName="192.0.2.1", fingerprint="0" * 64)},
    ]
    monkeypatch.setenv("MTN_CLOUD_TLS_TEST", key)
    saved = api.create(
        "web",
        domain_name=row["domainName"],
        certificate_pem=leaf,
        private_key_env="MTN_CLOUD_TLS_TEST",
    )
    assert saved.fingerprint == digest and mock_http.post.call_args.kwargs["sensitive"]
    with pytest.raises(MTNCloudError, match="Fingerprint mismatch"):
        api.update(
            1,
            name="web",
            domain_name="192.0.2.1",
            certificate_pem=leaf,
            private_key=key,
            chain_pem=leaf,
        )
    mock_http.put.assert_called_once()


def test_tls_checks_before_upload(sdk, certificate, mock_http):
    leaf, key, _ = certificate
    api = sdk.ssl_certificates
    with pytest.raises(ValueError, match="cover"):
        api.create("web", domain_name="other.test", certificate_pem=leaf, private_key=key)
    with pytest.raises(ValueError, match="public"):
        api.create("web", domain_name="app.example.org", certificate_pem=key, private_key=key)
    with pytest.raises(ValueError, match="PEM"):
        api.create(
            "web", domain_name="app.example.org", certificate_pem=leaf, private_key="invalid"
        )
    mock_http.post.assert_not_called()


def test_certificate_delete_verifies_name_and_absence(sdk, mock_http):
    api = sdk.ssl_certificates
    row = {"id": 1, "name": "app", "type": "internal"}
    mock_http.get.side_effect = [
        {"certificates": [row]},
        {"certificate": row},
        {"certificate": row},
        NotFoundError("gone"),
        NotFoundError("gone"),
    ]
    assert api.discover(name="app")[0].id == 1
    with pytest.raises(MTNCloudError, match="identity"):
        api.delete(1, expected_name="other")
    assert api.delete(1, expected_name="app")
    assert api.delete(1)
    mock_http.delete.assert_called_once()
