"""Pinned project policy enforcement and inventory reviews."""

import hashlib
import json

import pytest

from mtn_cloud.exceptions import ForbiddenError, MTNCloudError
from mtn_cloud.placement import PlacementPolicy, check_write

ORIGIN = "https://storage.example.org"
NET = {"id": 4, "site": {"id": 1}, "zone": {"id": 2}, "zonePool": {"id": 3}, "cidr": "10.0.0.0/24"}
VM = {
    "id": 5,
    "site": {"id": 1},
    "cloud": {"id": 2},
    "config": {"resourcePoolId": "pool-3"},
    "interfaces": [{"network": {"id": 4}}],
}
BUCKET = {"id": 6, "config": {"endpoint": ORIGIN + ":443/"}}


@pytest.fixture
def policy(tmp_path, mock_http, sdk):
    file = tmp_path / "policy"
    placement = {
        "group_id": 1,
        "cloud_id": 2,
        "project_id": 3,
        "network_ids": [4],
        "network_cidrs": [NET["cidr"]],
        "storage_origins": [ORIGIN],
        "owner": "ops",
        "evidence_ref": "ticket",
        "approval_id": "approved",
    }
    file.write_text(
        json.dumps(
            {
                "tenant_id": 8,
                "expires_at": "2099-01-01T00:00:00Z",
                "console_origin": sdk.config.url,
                "placements": [placement],
            }
        )
    )
    policy = PlacementPolicy.load(file, sha256=hashlib.sha256(file.read_bytes()).hexdigest())
    sdk.config.placement_policy = policy
    reads = {
        "/groups/1": {"group": {"id": 1, "cloudIds": [2]}},
        "/options/zonePools": {"data": [{"id": 3, "name": "test"}]},
    }
    for path, key, row in [
        ("networks", "network", NET),
        ("instances", "instance", VM),
        ("storage-buckets", "storageBucket", BUCKET),
    ]:
        reads["/" + path] = {key + "s": [row]}
        reads[f"/{path}/{row['id']}"] = {key: row}
    mock_http.get.side_effect = lambda path, **kw: reads[path]
    return policy, reads


def test_placement_inventory_correlates_interfaces_and_origins(policy, sdk, mock_http):
    pinned, reads = policy
    result = sdk.placements.review([3])
    assert result.complete and not result.exceptions
    assert result.policy_sha256 == pinned.sha256
    assert result.observations[2].network_ids == [4]
    assert result.observations[3].storage_origin == ORIGIN
    mock_http.verify_tenant.assert_called_once_with(8)
    reads["/groups/1"] = {"group": {"id": 1, "cloudIds": [9]}}
    reads["/networks/4"] = {"network": dict(NET, zone={"id": 7})}
    reads["/instances/5"] = {"instance": dict(VM, interfaces=[])}
    reads["/storage-buckets/6"] = {"storageBucket": dict(BUCKET, storageServer=8)}
    report = sdk.placements.review([3, 9])
    assert not report.complete
    assert report.exception_codes == [
        "project:3:project_not_verified",
        "project:9:project_not_in_policy",
        "network:4:outside_policy",
        "instance:5:incomplete_scope_or_interfaces",
        "storage_bucket:6:unmapped_storage_origin",
    ]
    reads["/instances/5"] = {"instance": {"id": 7}}
    with pytest.raises(MTNCloudError, match="detail"):
        sdk.placements.review([3])


def test_policy_rechecks_digest_and_console(policy, tmp_path):
    p, _ = policy
    with pytest.raises(ValueError, match="console"):
        p.check("https://other.example.org")
    (tmp_path / "policy").write_bytes(b"{}")
    with pytest.raises(ValueError, match="SHA"):
        p.check(p.console_origin)


def test_write_scope_rechecks_current_and_proposed_destination(policy, mock_http):
    p, reads = policy

    def check(method, path, **body):
        check_write(mock_http, p, method, path, body)

    check("POST", "/credentials")
    mock_http.get.assert_not_called()
    check("POST", "/networks", network=NET)
    check("PUT", "/networks/4", network={"name": "renamed"})
    check("DELETE", "/storage-buckets/6")
    check("POST", "/storage-buckets", storageBucket=BUCKET)
    check(
        "POST",
        "/instances",
        instance={"createBackup": False, "site": 1},
        zoneId=2,
        config=VM["config"],
        networkInterfaces=[{"networkId": "network-4"}],
    )
    check("PUT", "/instances/5", networkInterfaces=VM["interfaces"])
    with pytest.raises(ForbiddenError, match="CIDR"):
        check("PUT", "/networks/4", network={"cidr": "10.1.0.0/24"})
    with pytest.raises(ForbiddenError, match="outside"):
        check(
            "PUT",
            "/storage-buckets/6",
            storageBucket={"config": {"endpoint": "https://other.example.org"}},
        )
    with pytest.raises(ForbiddenError, match="requires"):
        check("POST", "/instances", instance={"createBackup": True})
    reads["/networks/4"] = {"network": dict(NET, id=7)}
    with pytest.raises(ForbiddenError, match="VM network"):
        check("PUT", "/instances/5/start")
    with pytest.raises(ForbiddenError, match="Wrong resource"):
        check("DELETE", "/networks/4")


def test_policy_rejects_unverifiable_writes(policy, mock_http):
    p, _ = policy
    for method, path in [("POST", "/jobs"), ("PUT", "/instances/5/unknown"), ("POST", "/networks")]:
        with pytest.raises(ForbiddenError):
            check_write(mock_http, p, method, path, {})
    with pytest.raises(ForbiddenError, match="outside"):
        p.network(dict(NET, id=10, cidr="10.1.0.0/24"))
    with pytest.raises(ForbiddenError, match="interfaces"):
        p.instance(mock_http, dict(VM, interfaces=[]))
    with pytest.raises(ValueError, match="HTTPS"):
        p.storage({"config": {"endpoint": "http://storage.example.org"}})


def test_client_policy_file_pins_tenant(policy, tmp_path, sdk):
    from mtn_cloud import MTNCloudConfig
    from mtn_cloud.http import HTTPClient

    pinned, _ = policy
    options = {"url": sdk.config.url, "token": "test", "placement_policy_file": tmp_path / "policy"}
    with pytest.raises(ValueError, match="together"):
        MTNCloudConfig(**options)
    options["placement_policy_sha256"] = pinned.sha256
    with pytest.raises(ValueError, match="conflicts"):
        MTNCloudConfig(**options, expected_tenant_id=9)
    config = MTNCloudConfig(**options)
    assert config.expected_tenant_id == 8
    with pytest.raises(ForbiddenError, match="destination"):
        HTTPClient(config).post("/jobs")
