"""Offline S3 contracts and guarded object mutations."""

import hashlib
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from mtn_cloud.exceptions import ForbiddenError, MTNCloudError, NotFoundError, ResourceConflictError
from mtn_cloud.resources.mos import MOSSession

ENDPOINT = "https://objects.example.org"
EMPTY = {"Owner": {"ID": "owner"}, "Buckets": []}
FULL = {**EMPTY, "Buckets": [{"Name": "logs"}]}


def error(status):
    exc = Exception()
    exc.response = {"ResponseMetadata": {"HTTPStatusCode": status}}
    return exc


@pytest.fixture
def s3():
    client = MagicMock()
    client.list_buckets.return_value = FULL
    return client


@pytest.fixture
def session(s3):
    with MOSSession(s3, ENDPOINT, "explicit", None) as session:
        yield session


def test_inventory_pins_owner_and_detects_repeated_pages(session, s3):
    page = dict(FULL, ContinuationToken="next")
    s3.list_buckets.side_effect = [
        page,
        dict(EMPTY, Buckets=[{"Name": "abc"}]),
        page,
        page,
        dict(EMPTY, Owner={"ID": "other"}),
        {},
    ]
    assert session.access().buckets == ["abc", "logs"]
    s3.list_buckets.assert_called_with(ContinuationToken="next")
    with pytest.raises(MTNCloudError, match="Repeated"):
        session.access()
    with pytest.raises(ForbiddenError):
        session.access()
    with pytest.raises(MTNCloudError, match="Missing"):
        session.access()


def test_bucket_lifecycle(session, s3):
    s3.list_buckets.side_effect = [EMPTY, FULL, FULL, FULL, FULL, EMPTY, EMPTY]
    s3.head_bucket.side_effect = [error(404), {}, {}, {}, {}, error(404), error(404)]
    assert session.create_bucket("logs")
    with pytest.raises(ResourceConflictError):
        session.create_bucket("logs")
    s3.list_objects_v2.side_effect = [{"Contents": [{"Key": "app"}]}, {"IsTruncated": False}]
    with pytest.raises(ResourceConflictError):
        session.delete_bucket("logs")
    assert session.delete_bucket("logs")
    assert not session.delete_bucket("logs")
    s3.delete_bucket.assert_called_once_with(Bucket="logs")


def test_bucket_guards(session, s3):
    with pytest.raises(ValueError, match="timeout"):
        session.delete_bucket("logs", timeout=-1)
    with pytest.raises(ValueError, match="bucket"):
        session.bucket_exists("bad..name")
    s3.head_bucket.side_effect = [error(404), error(503)]
    with pytest.raises(ResourceConflictError):
        session.bucket_exists("logs")
    with pytest.raises(MTNCloudError) as exc:
        session.bucket_exists("logs")
    assert exc.value.status_code == 503
    s3.delete_bucket.assert_not_called()


def obj(data):
    return {"Body": BytesIO(data), "ETag": data.decode(), "ContentLength": len(data)}


def test_conditional_object_lifecycle(session, s3, tmp_path):
    path = tmp_path / "app"
    path.write_bytes(b"one")
    s3.get_object.side_effect = [
        error(404),
        obj(b"one"),
        obj(b"one"),
        obj(b"one"),
        obj(b"two"),
        obj(b"two"),
        error(404),
        error(404),
    ]
    first = session.upload_file("logs", "app", path, sha256=hashlib.sha256(b"one").hexdigest())
    s3.put_object.assert_called_once_with(Bucket="logs", Key="app", Body=b"one", IfNoneMatch="*")
    assert session.put_object("logs", "app", b"one", previous=first, exclusive_writer=True) == first
    second = session.put_object("logs", "app", b"two", previous=first, exclusive_writer=True)
    s3.put_object.assert_called_with(Bucket="logs", Key="app", Body=b"two", IfMatch="one")
    assert s3.put_object.call_count == 2
    assert session.delete_object(second, exclusive_writer=True)
    s3.delete_object.assert_called_once_with(Bucket="logs", Key="app", IfMatch="two")
    assert not session.delete_object(second, exclusive_writer=True)


def test_changed_object_blocks_overwrite_and_delete(session, s3):
    s3.get_object.side_effect = [obj(b"one"), obj(b"two"), obj(b"two"), error(412)]
    first = session.get_object("logs", "app")
    with pytest.raises(ValueError, match="exclusive"):
        session.put_object("logs", "app", b"new", previous=first)
    with pytest.raises(ValueError, match="exclusive"):
        session.delete_object(first, exclusive_writer=False)
    with pytest.raises(ResourceConflictError):
        session.delete_object(first, exclusive_writer=True)
    with pytest.raises(ResourceConflictError):
        session.put_object("logs", "app", b"new", previous=first, exclusive_writer=True)
    with pytest.raises(ResourceConflictError):
        session.get_object("logs", "app")
    s3.put_object.assert_not_called()
    s3.delete_object.assert_not_called()


def test_transfer_integrity(session, s3, tmp_path):
    path = tmp_path / "file"
    with pytest.raises(ValueError, match="regular"):
        session.upload_file("logs", "app", path, sha256="")
    path.write_bytes(b"one")
    with pytest.raises(ValueError, match="SHA"):
        session.upload_file("logs", "app", path, sha256="bad")
    s3.put_object.assert_not_called()
    s3.get_object.side_effect = [dict(obj(b"one"), ContentLength=5), error(404), obj(b"wrong")]
    with pytest.raises(MTNCloudError, match="complete"):
        session.get_object("logs", "app")
    with pytest.raises(MTNCloudError, match="checksum"):
        session.put_object("logs", "app", b"data")


@pytest.fixture
def clean_mos(monkeypatch):
    for key in ("ENDPOINT", "ACCESS_KEY", "SECRET_KEY"):
        monkeypatch.delenv("MTN_MOS_" + key, raising=False)


def test_cypher_discovery_requires_unique_credentials(sdk, mock_http, clean_mos):
    who = {"user": {"account": {"name": "A-B"}}}
    key = {"id": 1, "itemKey": "secret/MOS-ab_access_key"}
    mock_http.get.side_effect = [
        who,
        {"cyphers": []},
        who,
        {"cyphers": []},
        who,
        {"cyphers": [key]},
    ]
    assert sdk.mos.discover() is None
    with pytest.raises(NotFoundError):
        sdk.mos.connect()
    with pytest.raises(MTNCloudError, match="unique"):
        sdk.mos.discover(ENDPOINT)


def test_mos_discovery_pins_endpoint(sdk, mock_http, clean_mos, s3, monkeypatch):
    boto = pytest.importorskip("boto3")
    factory = MagicMock()
    factory.return_value.client.return_value = s3
    monkeypatch.setattr(boto.session, "Session", factory)

    def secret(i, key, value):
        return {"cypher": {"itemKey": "secret/MOS-ab_" + key, "id": i}, "data": value}

    access = secret(1, "access_key", "ak")
    private = secret(2, "secret_key", "sk")
    mock_http.get.side_effect = [
        {"user": {"account": {"name": "AB"}}},
        {"cyphers": [access["cypher"], private["cypher"]]},
        NotFoundError("missing"),
        secret(3, "private_endpoint_url", ENDPOINT),
        access,
        private,
    ]
    result = sdk.mos.discover(ENDPOINT)
    assert result.configured and result.source == "cypher"
    assert factory.return_value.client.call_args.kwargs["aws_access_key_id"] == "ak"
    pin = s3.meta.events.register.call_args.args[1]
    pin(SimpleNamespace(url=ENDPOINT + "/logs"))
    with pytest.raises(ForbiddenError):
        pin(SimpleNamespace(url="https://other.example.org/logs"))
    s3.close.assert_called_once()
    with pytest.raises(ForbiddenError):
        sdk.mos.connect(ENDPOINT, access_key="ak", secret_key="sk", expected_owner_sha256="wrong")
    assert s3.close.call_count == 2
