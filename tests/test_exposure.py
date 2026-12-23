"""Review only verified instance, interface and rule evidence."""

import pytest

from mtn_cloud.exceptions import ForbiddenError, MTNCloudError
from mtn_cloud.models.exposure import ExposurePermit

UUID = "12345678-1234-1234-1234-123456789abc"
CARD = {
    "network": {"id": 1},
    "ipAddress": "10.0.0.1",
    "ipv6Address": None,
    "publicIpAddress": None,
    "publicIpv6Address": None,
}
VM = {
    "id": 1,
    "accountId": 2,
    "cloud": {"id": 3},
    "config": {"resourcePoolId": "pool-4"},
    "status": "running",
    "interfaces": [CARD],
    "containerDetails": [{"server": {"interfaces": [CARD]}}],
}
GROUP = {
    "id": 5,
    "accountId": 2,
    "active": True,
    "locations": [{"zonePool": 4, "zone": 3, "status": "available", "externalId": UUID}],
}
DEFAULT = {"data": [{"id": 5, "name": "default"}]}
WEB = {
    "externalId": UUID,
    "policy": "accept",
    "direction": "ingress",
    "sourceType": "cidr",
    "source": "10.0.0.0/24",
    "protocol": "tcp",
    "ruleType": "custom",
    "portRange": "443",
}


@pytest.fixture
def review(sdk, mock_http):
    mock_http.verify_tenant.return_value = 2

    def run(rules, vm=VM, **kwargs):
        mock_http.get.side_effect = [
            {"instance": vm},
            {"firewallEnabled": True, "securityGroups": [GROUP]},
            DEFAULT,
            {"securityGroup": dict(GROUP, rules=rules)},
        ]
        return sdk.exposure.review(1, project_id=4, forbid_public_ip=True, **kwargs)

    return run


def test_approved_subnet_and_port_range_and_unexpected_egress(review):
    egress = {
        "id": 2,
        "externalId": UUID,
        "policy": "accept",
        "direction": "egress",
        "sourceType": "all",
        "destinationType": "instance",
        "destination": "0.0.0.0/0",
        "protocol": "any",
    }
    report = review(
        [egress, dict(WEB, id=1), dict(WEB, id=3, source="2001:db8::/32", protocol="icmpv6")],
        permitted_ingress=[
            {"protocol": "tcp", "ports": "440-450", "cidr": "10.0.0.0/8"},
            {"protocol": "any", "cidr": "::/0"},
        ],
    )
    assert report.complete and not report.has_public_ip
    assert [r.result for r in report.rules] == ["permitted", "unexpected", "permitted"]
    assert report.unexpected_permits[0].rule_id == 2
    assert report.violations == ["group:5:rule:2:unexpected_permit"]


def test_unresolved_rules_keep_individual_reasons(review):
    cases = {
        "policy_unresolved": {"policy": "unknown"},
        "peer_group": {"sourceGroup": 1},
        "rule_type": {"ruleType": "unknown"},
        "remote_unresolved": {"sourceType": "instance"},
        "family_mismatch": {"ethertype": "ipv6"},
        "ambiguous_ports": {"destinationPortRange": "80"},
        "unrecognized_permit": {"portRange": "bad"},
    }
    rules = [dict(WEB, id=i, **changes) for i, changes in enumerate(cases.values(), 1)]
    result = review(
        rules
        + [
            rules[0],
            {"id": 9, "enabled": False},
            {
                "id": 10,
                "enabled": "unknown",
                "protocol": "all",
                "direction": "ingress",
                "policy": "accept",
                "sourceType": "cidr",
                "source": "::/0",
            },
        ]
    )
    assert {f"group:5:rule:{i}:{reason}" for i, reason in enumerate(cases, 1)} <= set(
        result.unresolved
    )
    assert {
        "group:5:invalid_rule_id",
        "group:5:rule:10:sync_unverified",
        "group:5:rule:10:status_unverified",
    } <= set(result.unresolved)
    assert result.rules[-2].result == "disabled"


def test_unsettled_vm_retains_public_ip_violation(review):
    vm = dict(
        VM,
        status="pending",
        connectionInfo=[{"ip": "::ffff:192.0.2.1"}],
        externalIp="127.0.0.1",
        interfaces="unknown",
        containerDetails=[{"server": {"interfaces": [{}, {}]}}],
    )
    result = review([{"id": 1, "externalId": UUID, "enabled": False}], vm)
    assert result.violations == ["public_ip"]
    assert {
        "interfaces_unverified",
        "address_unverified",
        "instance_unsettled",
        "group:5:rules_unverified",
    } <= set(result.unresolved)


def test_partial_group_visibility(sdk, mock_http):
    mock_http.verify_tenant.return_value = 2
    groups = [{"id": i, "accountId": 2} for i in (6, 7, 8, 8)]
    mock_http.get.side_effect = [
        {"instance": VM},
        {"firewallEnabled": False, "securityGroups": groups},
        DEFAULT,
        ForbiddenError(),
        {"securityGroup": {"id": 7}},
        {"securityGroup": dict(GROUP, id=8, active=False)},
        {"instance": VM},
        ForbiddenError(),
        {"data": []},
    ]
    result = sdk.exposure.review(1, project_id=4)
    assert result.violations == ["firewall_disabled"]
    assert {
        "invalid_membership",
        "missing_default_group",
        "group:6:unreadable",
        "group:7:scope_unverified",
        "group:8:status_unverified",
    } <= set(result.unresolved)
    assert sdk.exposure.review(1, project_id=4).unresolved == [
        "default_group_unverified",
        "firewall_unverified",
        "membership_unverified",
    ]


def test_refuse_unverifiable_vm(sdk, mock_http):
    mock_http.get.side_effect = [{}, {"instance": VM}]
    mock_http.verify_tenant.return_value = 2
    with pytest.raises(ValueError):
        sdk.exposure.review(0, project_id=4)
    for message in ("Missing", "Cannot verify"):
        with pytest.raises(MTNCloudError, match=message):
            sdk.exposure.review(1, project_id=7)


@pytest.mark.parametrize("protocol,ports", [("tcp", None), ("udp", "90-80"), ("icmp", "80")])
def test_invalid_permit_bounds(protocol, ports):
    with pytest.raises(ValueError):
        ExposurePermit(cidr="0.0.0.0/0", protocol=protocol, ports=ports)
