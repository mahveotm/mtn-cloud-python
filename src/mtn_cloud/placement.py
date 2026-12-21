"""Optional tenant-bound placement checks for writes to the MTN API."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from ipaddress import ip_network
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any
from urllib.parse import urlsplit

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    StrictInt,
    model_validator,
)

from mtn_cloud.exceptions import ForbiddenError

if TYPE_CHECKING:
    from mtn_cloud.http import HTTPClient


def https_origin(value: str) -> str:
    """Normalize an HTTPS origin without accepting embedded credentials or paths."""
    url = urlsplit(value)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.path not in ("", "/")
        or any(c in value for c in "?#%\\")
        or any(ord(c) <= 32 for c in value)
        or url.netloc.endswith(":")
        or url.port == 0
    ):
        raise ValueError("Expected an HTTPS origin without credentials, path or query")
    return "https://" + url.netloc.lower().removesuffix(":443")


ID = Annotated[StrictInt, Field(gt=0)]
Text = Annotated[str, Field(min_length=1)]


class Placement(BaseModel):
    """One approved group, cloud and project, with its own network and storage allowlists."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    group_id: ID
    cloud_id: ID
    project_id: ID
    network_ids: tuple[ID, ...] = ()
    network_cidrs: tuple[str, ...] = ()
    storage_origins: tuple[str, ...] = ()
    owner: Text
    evidence_ref: Text
    approval_id: Text


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate key in placement policy")
    return result


class PlacementPolicy(BaseModel):
    """An approved snapshot. Use load() to pin a provider policy file to a trusted digest."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    tenant_id: ID
    console_origin: str
    expires_at: AwareDatetime
    placements: tuple[Placement, ...] = Field(min_length=1)
    _source: tuple[Path, str] | None = PrivateAttr(default=None)

    @model_validator(mode="after")
    def _validate_policy(self) -> PlacementPolicy:
        self.check(self.console_origin)
        projects = [p.project_id for p in self.placements]
        networks = [i for p in self.placements for i in p.network_ids]
        origins = [https_origin(o) for p in self.placements for o in p.storage_origins]
        for keys in (projects, networks, origins):
            if len(set(keys)) != len(keys):
                raise ValueError("Projects, network IDs and storage origins must be unique")
        for p in self.placements:
            if any(str(ip_network(c)) != c for c in p.network_cidrs):
                raise ValueError("Placement requires exact canonical network CIDRs")
        return self

    @staticmethod
    def _read(file: Path, digest: str) -> bytes:
        if not file.is_file():
            raise ValueError("Placement policy must be a regular file")
        with file.open("rb") as stream:
            data = stream.read(1048577)
        if len(data) > 1048576 or hashlib.sha256(data).hexdigest() != digest.lower():
            raise ValueError("Placement policy exceeds 1 MiB or does not match its SHA-256")
        return data

    @classmethod
    def load(cls, file: str | Path, *, sha256: str) -> PlacementPolicy:
        path = Path(file).absolute()
        policy = cls.model_validate(json.loads(cls._read(path, sha256), object_pairs_hook=_unique))
        policy._source = (path, sha256)
        return policy

    @property
    def sha256(self) -> str | None:
        """Digest of the approved bytes, absent for policies constructed in memory."""
        return self._source[1].lower() if self._source else None

    def check(self, console: str) -> None:
        if https_origin(console) != https_origin(
            self.console_origin
        ) or self.expires_at <= datetime.now(timezone.utc):
            raise ValueError("Placement policy expired or does not cover this console")
        if self._source:
            self._read(*self._source)

    def scope(self, group: int, cloud: int, project: int) -> Placement:
        for p in self.placements:
            if (group, cloud, project) == (p.group_id, p.cloud_id, p.project_id):
                return p
        raise ForbiddenError("Group, cloud and project are outside the approved placement")

    def storage(self, bucket: dict[str, Any]) -> Placement:
        if bucket.get("storageServer") is not None:
            raise ForbiddenError("Cannot verify storage server override")
        endpoint = https_origin(bucket["config"]["endpoint"])
        for p in self.placements:
            if endpoint in map(https_origin, p.storage_origins):
                return p
        raise ForbiddenError("Storage endpoint is outside the approved placement")

    def network(self, network: dict[str, Any], *, new: bool = False) -> Placement:
        p = self.scope(
            _ref(network.get("group") or network.get("site")),
            _ref(network["zone"]),
            _ref(network["zonePool"]),
        )
        if network.get("site") and _ref(network["site"]) != p.group_id:
            raise ForbiddenError("Network site conflicts with placement")
        nid = None if new else _ref(network)
        pinned = any(nid in other.network_ids for other in self.placements)
        if nid in p.network_ids or (not pinned and network.get("cidr") in p.network_cidrs):
            return p
        raise ForbiddenError("Network is outside the approved placement")

    def instance(self, http: HTTPClient, vm: dict[str, Any], *, new: bool = False) -> Placement:
        config = vm["config"]
        pool = str(config["resourcePoolId"]).removeprefix("pool-")
        p = self.scope(
            _ref(vm.get("group") or vm.get("site")),
            _ref(vm.get("zoneId") if new else vm["cloud"]),
            _ref(pool),
        )
        if vm.get("site") and _ref(vm["site"]) != p.group_id:
            raise ForbiddenError("VM site conflicts with placement")
        interfaces = vm.get("networkInterfaces") if new else vm.get("interfaces")
        if (
            not interfaces
            or len(vm.get("containers") or []) > 1
            or len(vm.get("containerDetails") or []) > 1
        ):
            raise ForbiddenError("Cannot verify all VM interfaces")
        for nic in interfaces:
            ref = nic.get("network") or nic.get("networkId")
            if isinstance(ref, dict):
                ref = ref.get("id")
            nid = _ref(str(ref).removeprefix("network-"))
            network = http.get(f"/networks/{nid}")["network"]
            if _ref(network) != nid or self.network(network) != p:
                raise ForbiddenError("VM network is outside the approved placement")
        return p


def _ref(value: Any) -> int:
    if isinstance(value, dict):
        value = value.get("id")
    if not re.fullmatch("[1-9][0-9]*", str(value)):
        raise ValueError("A positive placement ID is required")
    return int(value)


def check_write(
    http: HTTPClient, policy: PlacementPolicy, method: str, path: str, body: dict[str, Any]
) -> None:
    """Reject indirect operations whose destination is unknown. Re-read existing targets."""
    from mtn_cloud.resources.projects import ProjectsResource

    if (
        method == "POST"
        and path == "/credentials"
        or (method in ("DELETE", "PUT") and re.fullmatch(r"/credentials/[1-9][0-9]*", path))
        or (method in ("DELETE", "POST") and path.startswith("/cypher/secret/"))
    ):
        return
    match = re.fullmatch(
        r"/(instances|networks|storage-buckets)(?:/([1-9][0-9]*)(?:/([a-z-]+))?)?", path
    )
    if not match:
        raise ForbiddenError("Placement policy cannot verify this operation's destination")
    collection, target, action = match.groups()
    new = target is None
    if (
        new
        and method != "POST"
        or (target and not action and method not in ("PUT", "DELETE"))
        or (
            action
            and not (
                collection == "instances"
                and (
                    method == "PUT"
                    and action in ("start", "restart", "stop", "suspend", "resize")
                    or method == "POST"
                    and action == "security-groups"
                )
            )
        )
    ):
        raise ForbiddenError("Unsupported placement operation")
    key = {"instances": "instance", "networks": "network", "storage-buckets": "storageBucket"}[
        collection
    ]
    try:
        fields = body.get(key, {})
        current = {} if new else http.get(f"/{collection}/{target}", sensitive=True)[key]
        if not new and _ref(current) != int(target):
            raise ForbiddenError("Wrong resource returned during placement verification")
        if collection == "instances":
            if new and (
                body.get("taskSetId")
                or (body.get("config") or {}).get("osExternalNetworkId")
                or fields.get("createBackup") is not False
            ):
                raise ForbiddenError(
                    "Placement requires disabling backup, external networks and workflows"
                )
            vm = {**fields, **body} if new else current
            placement = policy.instance(http, vm, new=new)
            if not new and "networkInterfaces" in body:
                policy.instance(http, {**vm, "interfaces": body["networkInterfaces"]})
        elif collection == "networks":
            if not new and "cidr" in fields and fields["cidr"] != current.get("cidr"):
                raise ForbiddenError("Placement policy forbids changing a network CIDR")
            placement = policy.network({**current, **fields}, new=new)
            if not new and policy.network(current) != placement:
                raise ForbiddenError("Network placement changed")
        else:
            merged = {
                **current,
                **fields,
                "config": {**(current.get("config") or {}), **(fields.get("config") or {})},
            }
            placement = policy.storage(merged)
            if not new and policy.storage(current) != placement:
                raise ForbiddenError("Storage placement changed")
        project = ProjectsResource(http).get(
            placement.project_id, group=placement.group_id, cloud_id=placement.cloud_id
        )
        if project.code != f"pool-{project.id}":
            raise ForbiddenError("Cannot confirm project code")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ForbiddenError("Missing or invalid placement data") from exc
