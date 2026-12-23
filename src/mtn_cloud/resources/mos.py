"""Direct S3-compatible MTN Object Storage operations, separate from registrations."""

from __future__ import annotations

import hashlib
import os
import re
from contextlib import closing
from importlib import import_module
from pathlib import Path
from typing import Any

from mtn_cloud.exceptions import ForbiddenError, MTNCloudError, NotFoundError, ResourceConflictError
from mtn_cloud.http import HTTPClient
from mtn_cloud.models.mos import MOSAccess, MOSObject
from mtn_cloud.placement import https_origin
from mtn_cloud.resources.base import validate_polling, wait_for
from mtn_cloud.resources.identity import CypherResource

_LIMIT = 16 * 1024 * 1024


class MOSResource:
    """Open an independently authenticated, endpoint-pinned object storage session."""

    def __init__(self, http: HTTPClient) -> None:
        self._http = http

    def _keys(self, endpoint: str) -> tuple[str, str] | None:
        self._http.require_verified_https()
        user = self._http.get("/whoami", sensitive=True)["user"]
        tenant = re.sub("[^a-z0-9]", "", user["account"]["name"].lower())
        if not tenant:
            raise MTNCloudError("Missing MOS tenant name")
        cypher = CypherResource(self._http)
        items = {
            item.item_key.removeprefix("secret/")
            for item in cypher.inventory.iter_all()
            if item.item_key.startswith(f"secret/MOS-{tenant}_")
        }
        prefixes = [
            s.removesuffix("access_key")
            for s in items
            if s.endswith("_access_key") and s.removesuffix("access_key") + "secret_key" in items
        ]
        if not items:
            return None
        if len(prefixes) != 1 or "/" in prefixes[0]:
            raise MTNCloudError("Expected a unique MOS credential group for this tenant")

        if not endpoint:
            raise ValueError("Pin a trusted MOS HTTPS endpoint before reading Cypher credentials")

        def read(key: str) -> str:
            return cypher.get(prefixes[0] + key).value.get_secret_value().strip()

        for key in ("public_endpoint_url", "private_endpoint_url"):
            try:
                if read(key).rstrip("/") == endpoint:
                    return read("access_key"), read("secret_key")
            except NotFoundError:
                continue
        raise ForbiddenError("The pinned MOS endpoint does not match Cypher")

    def discover(self, endpoint: str | None = None) -> MOSAccess | None:
        """Check environment or tenant Cypher configuration. None means no credentials."""
        result = self._open(endpoint)
        if result is None:
            return None
        session, access = result
        session.close()
        return access

    def connect(
        self,
        endpoint: str | None = None,
        *,
        access_key: str | None = None,
        secret_key: str | None = None,
        expected_owner_sha256: str | None = None,
    ) -> MOSSession:
        """Use explicit keys, MTN_MOS_* environment variables, or tenant Cypher credentials."""
        result = self._open(
            endpoint,
            access_key=access_key,
            secret_key=secret_key,
            expected_owner_sha256=expected_owner_sha256,
        )
        if result is None:
            raise NotFoundError("No MOS credentials were found")
        return result[0]

    def _open(
        self,
        endpoint: str | None = None,
        *,
        access_key: str | None = None,
        secret_key: str | None = None,
        expected_owner_sha256: str | None = None,
    ) -> tuple[MOSSession, MOSAccess] | None:
        if self._http.config.placement_policy:
            raise ForbiddenError("Direct MOS operations cannot verify project placement")
        supplied = endpoint or os.environ.get("MTN_MOS_ENDPOINT", "")
        endpoint = https_origin(supplied) if supplied else ""
        source = "explicit"
        if access_key is None and secret_key is None:
            source = "environment"
            access_key = os.environ.get("MTN_MOS_ACCESS_KEY")
            secret_key = os.environ.get("MTN_MOS_SECRET_KEY")
        if access_key is None and secret_key is None:
            source = "cypher"
            keys = self._keys(endpoint)
            if keys is None:
                return None
            access_key, secret_key = keys
        if not endpoint:
            raise ValueError("Pin a trusted MOS HTTPS endpoint")
        if not access_key or not secret_key:
            raise ValueError("Both MOS keys are required")
        try:
            boto3 = import_module("boto3")
            config = import_module("botocore.config").Config
        except ImportError:
            raise ImportError("Install mtn-cloud[mos] to use direct object storage") from None
        client = boto3.session.Session().client(
            "s3",
            endpoint_url=endpoint,
            region_name="us-east-1",
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            verify=True,
            config=config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                retries={"total_max_attempts": 1},
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )

        # The S3 region redirector can otherwise move a signed request away from the pinned endpoint.
        def pin(request: Any, **kwargs: Any) -> None:
            if not request.url.startswith(endpoint + "/"):
                raise ForbiddenError("Refusing an MOS endpoint change")

        client.meta.events.register("before-send.s3", pin)
        session = MOSSession(client, endpoint, source, expected_owner_sha256)
        try:
            access = session.access()
        except Exception:
            session.close()
            raise
        return session, access


class MOSSession:
    """Use as a context manager. Serialize all writers to each dedicated key externally."""

    def __init__(self, client: Any, endpoint: str, source: str, owner: str | None) -> None:
        self._client = client
        self._endpoint = endpoint
        self._source = source
        self._owner = owner

    def __enter__(self) -> MOSSession:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def _call(self, method: str, **kwargs: Any) -> dict[str, Any]:
        try:
            result: dict[str, Any] = getattr(self._client, method)(**kwargs)
            return result
        except Exception as exc:
            status = getattr(exc, "response", {}).get("ResponseMetadata", {}).get("HTTPStatusCode")
            if status == 404:
                raise NotFoundError("MOS resource not found") from None
            if status in (409, 412):
                raise ResourceConflictError("MOS object or bucket changed") from None
            raise MTNCloudError(
                "MOS request failed. Inspect inventory before retrying.", status_code=status
            ) from None

    def access(self) -> MOSAccess:
        """Verify the storage owner on every page and return its bucket names."""
        owned: set[str] = set()
        seen: set[str] = set()
        params: dict[str, str] = {}
        while True:
            page = self._call("list_buckets", **params)
            owner = (page.get("Owner") or {}).get("ID")
            if not owner or not isinstance(page.get("Buckets"), list):
                raise MTNCloudError("Missing MOS owner or bucket inventory")
            digest = hashlib.sha256(owner.encode()).hexdigest()
            if self._owner is not None and self._owner != digest:
                raise ForbiddenError("MOS owner changed")
            self._owner = digest
            owned.update(row["Name"] for row in page["Buckets"])
            token = page.get("ContinuationToken")
            if not token:
                return MOSAccess(
                    endpoint=self._endpoint,
                    owner_sha256=digest,
                    source=self._source,
                    buckets=sorted(owned),
                )
            if token in seen:
                raise MTNCloudError("Repeated MOS inventory page")
            seen.add(token)
            params = {"ContinuationToken": token}

    def _visibility(self, bucket: str) -> tuple[bool, bool]:
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket) or ".." in bucket:
            raise ValueError("Invalid MOS bucket name")
        owned = bucket in self.access().buckets
        try:
            self._call("head_bucket", Bucket=bucket)
        except NotFoundError:
            return owned, False
        return owned, True

    def bucket_exists(self, bucket: str) -> bool:
        owned, visible = self._visibility(bucket)
        if owned != visible:
            raise ResourceConflictError("MOS owner inventory disagrees with bucket visibility")
        return owned

    def create_bucket(self, bucket: str, *, timeout: float = 120) -> bool:
        validate_polling(timeout)
        if self.bucket_exists(bucket):
            raise ResourceConflictError("Bucket already exists")
        self._call("create_bucket", Bucket=bucket)
        wait_for(
            lambda: self._visibility(bucket),
            all,
            timeout=timeout,
            description=f"visibility of {bucket}",
        )
        return True

    def delete_bucket(self, bucket: str, *, timeout: float = 120) -> bool:
        validate_polling(timeout)
        if not self.bucket_exists(bucket):
            return False
        listing = self._call("list_objects_v2", Bucket=bucket, MaxKeys=1)
        if listing.get("Contents") or listing.get("IsTruncated") is not False:
            raise ResourceConflictError("Cannot confirm an empty bucket")
        self._call("delete_bucket", Bucket=bucket)
        wait_for(
            lambda: self._visibility(bucket),
            lambda state: not any(state),
            timeout=timeout,
            description=f"deletion of {bucket}",
        )
        return True

    def get_object(self, bucket: str, key: str) -> MOSObject | None:
        """Hash the actual bytes of an owned object. None indicates an absent key."""
        if not key or len(key.encode()) > 1024 or set(key.split("/")).intersection({".", "..", ""}):
            raise ValueError("Expected a dedicated MOS object key")
        if not self.bucket_exists(bucket):
            raise NotFoundError("MOS bucket is absent from owner inventory")
        try:
            response = self._call("get_object", Bucket=bucket, Key=key)
        except NotFoundError:
            return None
        with closing(response["Body"]) as stream:
            data = stream.read(_LIMIT + 1)
        if (
            not response.get("ETag")
            or len(data) > _LIMIT
            or len(data) != response.get("ContentLength")
        ):
            raise MTNCloudError("Expected a complete MOS object up to 16 MiB with an ETag")
        return MOSObject(
            bucket=bucket,
            key=key,
            endpoint=self._endpoint,
            owner_sha256=self._owner or "",
            sha256=hashlib.sha256(data).hexdigest(),
            etag=response["ETag"],
            size=len(data),
        )

    def upload_file(
        self,
        bucket: str,
        key: str,
        source: str | Path,
        *,
        sha256: str,
        previous: MOSObject | None = None,
        exclusive_writer: bool = False,
    ) -> MOSObject:
        """Pin and upload the exact file bytes read, with the same guards as put_object."""
        if len(key) > 1024 or not re.fullmatch(
            r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*(/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*)*", key
        ):
            raise ValueError("Invalid MOS file key")
        path = Path(source)
        if not path.is_file() or path.stat().st_size > _LIMIT:
            raise ValueError("Expected a regular file of at most 16 MiB")
        with path.open("rb") as stream:
            data = stream.read(_LIMIT + 1)
        if len(data) > _LIMIT or hashlib.sha256(data).hexdigest() != sha256:
            raise ValueError("MOS source exceeds 16 MiB or does not match the supplied SHA-256")
        return self.put_object(
            bucket, key, data, previous=previous, exclusive_writer=exclusive_writer
        )

    def put_object(
        self,
        bucket: str,
        key: str,
        data: bytes,
        *,
        previous: MOSObject | None = None,
        exclusive_writer: bool = False,
    ) -> MOSObject:
        """Create a new key or conditionally replace an unchanged, exclusively owned object."""
        if not isinstance(data, bytes) or len(data) > _LIMIT:
            raise ValueError("Provide at most 16 MiB of bytes")
        if previous is not None and exclusive_writer is not True:
            raise ValueError("Confirm exclusive writer access to update an object")
        if self.get_object(bucket, key) != previous:
            raise ResourceConflictError("MOS object changed or already exists")
        digest = hashlib.sha256(data).hexdigest()
        if previous and previous.sha256 == digest:
            return previous
        condition = {"IfMatch": previous.etag} if previous else {"IfNoneMatch": "*"}
        self._call("put_object", Bucket=bucket, Key=key, Body=data, **condition)
        current = self.get_object(bucket, key)
        if not current or current.sha256 != digest:
            raise MTNCloudError("MOS upload checksum unconfirmed. Inspect the key before retrying.")
        return current

    def delete_object(self, previous: MOSObject, *, exclusive_writer: bool) -> bool:
        if exclusive_writer is not True:
            raise ValueError("Confirm exclusive writer access to delete an object")
        current = self.get_object(previous.bucket, previous.key)
        if current is None:
            return False
        if current != previous:
            raise ResourceConflictError("MOS object changed since the last read")
        self._call("delete_object", Bucket=current.bucket, Key=current.key, IfMatch=current.etag)
        if self.get_object(current.bucket, current.key):
            raise MTNCloudError("MOS object deletion unconfirmed")
        return True
