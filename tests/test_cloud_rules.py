"""Catalog markers, synchronized rule identity and safe removal."""

from unittest.mock import patch

import pytest

from mtn_cloud.exceptions import MTNCloudError, NotFoundError

UUID = "abcdef12-1111-1111-1111-111111111111"
GROUP = {
    "id": 1,
    "name": "web",
    "active": True,
    "locations": [{"status": "available", "externalId": UUID, "zonePool": {"id": 3}}],
}
NONCE = "a" * 24
TAG = f"tf-1-{NONCE}"
RULE_ID = f"catalog-7-{NONCE}"
HEADER = "Rules of 'web' in the cloud: "
LINE = f"  - [abcdef12] ingress IPv4 TCP 443 from 10.0.0.0/8 ({TAG} web)"
INVENTORY = HEADER + "1\n" + LINE


@pytest.fixture
def workflow(sdk, mock_http, monkeypatch):
    monkeypatch.setattr("mtn_cloud.resources._cloud_rules.secrets.token_hex", lambda n: NONCE)
    group = dict(GROUP)
    outputs = []

    def read(path, **kwargs):
        if path == "/security-groups/1":
            return {"securityGroup": group}
        if path == "/catalog/items/7":
            return {"item": {"id": 7, "execution": {"id": 8, "status": "complete"}}}
        if path == "/catalog-item-types":
            return {"catalogItemTypes": [{"id": 1, "code": "sgr-rules", "name": "Rules"}]}
        if path == "/catalog/types/1":
            return {
                "catalogItemType": {
                    "id": 1,
                    "optionTypes": [
                        {"id": 1, "type": "select", "fieldName": "sgrRemoteGroup1"},
                        {"id": 2, "type": "select", "fieldName": "sgrProject"},
                    ],
                }
            }
        if path == "/options/list":
            return {"data": [{"name": "peer", "value": UUID}]}
        assert path == "/job-executions/8"
        event = {"processType": {"code": "executeTask"}, "output": outputs[0]}
        return {"jobExecution": {"id": 8, "status": "success", "process": {"events": [event]}}}

    mock_http.get.side_effect = read

    def submit(code, form):
        assert code == "sgr-rules"
        outputs[:] = [results.pop(0)]
        return 7

    results = []
    with patch(
        "mtn_cloud.resources.catalog.CatalogOrderResource._submit_workflow", side_effect=submit
    ) as orders:
        yield sdk.security_groups, group, results, orders


def test_create_refresh_and_remove_exact_rule(workflow):
    groups, group, outputs, orders = workflow
    outputs.extend([INVENTORY, INVENTORY, HEADER + "0"])
    rule = groups.create_cloud_rule(
        1, remote="10.0.0.0/8", protocol="tcp", destination_port_range="443", name="web"
    )
    assert rule.id == RULE_ID and orders.call_args.args[1]["sgrDescription1"] == TAG + " web"
    assert groups.refresh_cloud_rule(rule) == rule
    row = {
        "id": 5,
        "externalId": UUID,
        "sourceType": "cidr",
        "source": rule.remote,
        "protocol": "tcp",
        "direction": "ingress",
        "portRange": "443",
    }
    group["rules"] = [row]
    synced = groups.refresh_cloud_rule(rule)
    assert synced.external_id == UUID
    row.update(name=TAG, enabled=False)
    with pytest.raises(MTNCloudError, match="differ"):
        groups.refresh_cloud_rule(synced)
    assert groups.delete_cloud_rule(synced)
    assert orders.call_args.args[1]["sgrRules"] == "abcdef12"


def test_ipv6_group_rule_and_missing_marker(workflow):
    groups, group, outputs, orders = workflow
    outputs.extend(
        [
            HEADER + f"1\n  - [abcdef12] egress IPv6 ICMPv6 to group peer ({TAG})",
            HEADER + "0",
            HEADER + "0",
        ]
    )
    rule = groups.create_cloud_rule(
        1, protocol="icmp", ethertype="IPv6", remote=UUID, direction="egress"
    )
    assert rule.remote == UUID and orders.call_args.args[1]["sgrProtocol1"] == "ipv6-icmp"
    group["rules"] = [
        {
            "id": 2,
            "name": TAG,
            "destinationType": "group",
            "destination": UUID,
            "protocol": "icmpv6",
            "direction": "egress",
            "externalId": UUID,
        }
    ]
    assert groups.refresh_cloud_rule(rule).external_id == UUID
    with pytest.raises(NotFoundError):
        groups.get_cloud_rule(1, RULE_ID)
    with pytest.raises(MTNCloudError, match="Refusing"):
        groups.delete_cloud_rule(rule)
    assert orders.call_args.args[1]["sgrAction"] == "list"


def test_ambiguous_inventory_preserves_reconciliation_id(workflow):
    groups, _, outputs, _ = workflow
    outputs.extend(
        [HEADER + "2\n" + LINE, INVENTORY + "\n" + LINE, INVENTORY.replace("from", "to")]
    )
    with pytest.raises(MTNCloudError, match="Incomplete") as exc:
        groups.create_cloud_rule(
            1, protocol="tcp", remote="10.0.0.0/8", destination_port_range="443"
        )
    assert exc.value.response["rule_id"] == RULE_ID and exc.value.response["order_id"] == 7
    for reason in ("Ambiguous", "ownership"):
        with pytest.raises(MTNCloudError, match=reason):
            groups.get_cloud_rule(1, RULE_ID)


def test_reject_invalid_rule_before_order(workflow):
    groups, group, _, orders = workflow
    for proto, port in [("icmp", "80"), ("tcp", "90-80")]:
        with pytest.raises(ValueError, match="port"):
            groups.create_cloud_rule(
                1, remote="10.0.0.0/8", protocol=proto, destination_port_range=port
            )
    group["active"] = False
    with pytest.raises(ValueError, match="Activate"):
        groups.create_cloud_rule(1, remote=UUID, protocol="icmp")
    orders.assert_not_called()


def test_group_location_and_activation(sdk, mock_http, immediate_polling):
    groups = sdk.security_groups
    pending = {"securityGroup": dict(GROUP, active=False, locations=[])}
    ready = {"securityGroup": GROUP}
    mock_http.post.return_value = pending
    mock_http.get.side_effect = [
        ready,
        NotFoundError("pending"),
        pending,
        ready,
        ready,
        {"securityGroups": [GROUP]},
    ]
    assert groups.create("web", cloud_id=2, resource_pool_id=3).active
    assert groups.wait_for_location(1, resource_pool_id=3).verified_external_id == UUID
    with pytest.raises(MTNCloudError, match="different project"):
        groups.wait_for_location(1, resource_pool_id=4)
    assert groups.get_by_name("web", resource_pool_id=3).id == 1
