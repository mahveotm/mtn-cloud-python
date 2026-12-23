"""State transitions and readback checks for the public compute API."""

import pytest

from mtn_cloud.exceptions import ForbiddenError, MTNCloudError, NotFoundError, ValidationError
from mtn_cloud.models.instance import InstanceNetwork

CARD = {"id": 1, "primaryInterface": True, "network": {"id": 4}}
ROOT = {
    "id": 1,
    "name": "root",
    "size": 10,
    "rootVolume": True,
    "storageType": 11,
    "datastoreId": 1,
}
DATA = dict(ROOT, id=2, name="data", rootVolume=False)
VM = {
    "id": 1,
    "name": "web",
    "status": "running",
    "containers": [2],
    "group": {"id": 1},
    "cloud": {"id": 2},
    "config": {"resourcePoolId": 3},
    "type": "vm",
    "layout": {"id": 5},
    "plan": {"id": 6},
    "volumes": [ROOT],
    "containerDetails": [{"server": {"id": 7, "interfaces": [CARD]}}],
}


def vm(**changes):
    return {"instance": VM | changes}


def net(i):
    return {"network": {"id": i, "zonePool": {"id": 3}, "zone": {"id": 2}, "site": {"id": 1}}}


def test_scoped_discovery_and_detail_identity(sdk, mock_http):
    vms = sdk.instances
    site = {"group": {"id": 1, "cloudIds": [2]}}
    pools = {"data": [{"id": 3, "name": "project"}]}
    listing = {"instances": [VM, dict(VM, id=8, config={"resourcePoolId": 9})]}
    mock_http.get.side_effect = [
        site,
        pools,
        listing,
        listing,
        vm(),
        vm(id=8, config={"resourcePoolId": 9}),
        vm(),
        vm(id=8),
        {"instances": []},
        site,
        pools,
    ]
    rows = vms.discover(group=1, cloud_id=2, resource_pool="project")
    assert [(v.id, v.type_code, v.layout_id, v.resource_pool_id) for v in rows] == [
        (1, "vm", 5, "pool-3")
    ]
    with pytest.raises(ValueError, match="ambiguous"):
        vms.lookup(name="web")
    assert vms.lookup(instance_id=1).network_ids == [4]
    with pytest.raises(MTNCloudError, match="ID"):
        vms.lookup(instance_id=1)
    with pytest.raises(NotFoundError):
        vms.lookup(name="missing")
    assert vms.get_resource_pool("project", group=1).id == 3


def test_metadata_updates_and_history(sdk, mock_http):
    vms = sdk.instances
    mock_http.put.side_effect = [vm(instanceContext="dev"), {"success": True}]
    mock_http.get.side_effect = [vm(), {"processes": [{"id": 4}]}, {"url": "console"}]
    assert (
        vms.update(
            1, name="web", description="", environment="dev", labels=[], tags={"app": "web"}
        ).environment
        == "dev"
    )
    assert mock_http.put.call_args.kwargs["json"]["instance"]["tags"] == [
        {"name": "app", "value": "web"}
    ]
    assert vms.update(1, description="new", apply_defaults=False).id == 1
    assert vms.get_history(1, max_results=1) == [{"id": 4}]
    mock_http.get.assert_called_with("/instances/1/history", params={"max": 1})
    assert vms.get_console(1) == {"url": "console"}


def test_power_transitions_do_not_repeat_inflight_requests(sdk, mock_http, immediate_polling):
    vms = sdk.instances
    stopped = vm(status="stopped")
    mock_http.get.side_effect = [
        vm(status="warning"),
        vm(),
        stopped,
        vm(status="starting"),
        vm(),
        vm(),
        vm(),
        vm(status="restarting"),
        vm(),
        vm(status="building"),
        vm(status="error"),
    ]
    assert vms.set_power(1, "running").status == "warning"
    assert vms.set_power(1, "stopped").is_stopped
    assert vms.set_power(1, "running").is_running
    assert vms.restart(1, wait=True).is_running
    with pytest.raises(ValidationError, match="stable"):
        vms.set_power(1, "running")
    with pytest.raises(MTNCloudError, match="entered"):
        vms.set_power(1, "stopped")
    assert [c.args[0] for c in mock_http.put.call_args_list] == [
        "/instances/1/stop",
        "/instances/1/restart",
    ]


def test_bound_actions_and_status_waits(sdk, mock_http, immediate_polling):
    vms = sdk.instances
    stopped = vm(status="stopped")
    mock_http.get.side_effect = [
        vm(),
        vm(status="stopping"),
        stopped,
        vm(),
        vm(),
        vm(status="suspended"),
        vm(status="failed"),
    ]
    current = vms.get(1)
    current.stop()
    assert vms.wait_until_stopped(1).is_stopped
    assert current.start().is_running
    assert current.restart().id == 1
    assert current.suspend().status == "suspended"
    with pytest.raises(RuntimeError, match="failed"):
        vms.wait_until_running(1)
    assert current.delete(force=True)


def test_delete_confirms_once_and_handles_absent_vm(sdk, mock_http):
    missing = NotFoundError("gone")
    mock_http.get.side_effect = [vm(), missing, missing, vm(id=2)]
    assert sdk.instances.delete(1, wait=True, preserve_volumes=True)
    assert sdk.instances.delete(1, wait=True)
    with pytest.raises(MTNCloudError, match="identity"):
        sdk.instances.delete(1, wait=True)
    mock_http.delete.assert_called_once_with("/instances/1", params={"preserveVolumes": "on"})


def test_change_plan_checks_root_capacity(sdk, mock_http):
    plans = {
        "plans": [
            {"id": i, "name": f"plan{i}", "maxStorage": size << 30}
            for i, size in [(6, 10), (7, 5), (8, 20)]
        ]
    }
    mock_http.get.side_effect = [
        vm(),
        plans,
        vm(),
        plans,
        vm(),
        plans,
        vm(plan={"id": 8}),
        vm(volumes=[ROOT, DATA]),
    ]
    change = sdk.instances.change_plan
    assert change(1, "plan6").plan.id == 6
    with pytest.raises(ValidationError, match="shrink"):
        change(1, 7)
    assert change(1, 8).plan.id == 8
    with pytest.raises(ValidationError, match="data disks"):
        change(1, 8)
    mock_http.put.assert_called_once_with(
        "/instances/1/resize", json={"instance": {"plan": {"id": 8}}}
    )


def test_attachment_update_preserves_disk_and_primary_card(sdk, mock_http):
    added = dict(DATA, name="extra", size=5, id=3)
    updated = vm(
        interfaces=[{"network": {"id": 9}}, CARD], volumes=[ROOT, dict(DATA, size=20), added]
    )
    mock_http.get.side_effect = [vm(volumes=[ROOT, DATA]), net(4), net(9), updated]
    result = sdk.instances.update_attachments(
        1, add_network_ids=[9], add_disks={"extra": 5}, grow_disks={"data": 20}
    )
    assert result.network_ids == [4, 9]
    body = mock_http.put.call_args.kwargs["json"]
    assert not body["deleteOriginalVolumes"]
    assert [(v["id"], v["size"]) for v in body["volumes"]] == [(1, 10), (2, 20), (-1, 5)]
    assert body["networkInterfaces"][0] == {"id": 1, "network": {"id": "network-4"}}


def test_attachment_refuses_incomplete_or_conflicting_inventory(sdk, mock_http):
    change = sdk.instances.update_attachments
    mock_http.get.side_effect = [
        vm(containerDetails=[]),
        vm(interfaces=[{"network": {"id": 8}}]),
        vm(),
        vm(),
        net(4),
        vm(volumes=[ROOT, ROOT]),
        net(4),
    ]
    for error in ("interfaces", "disagree"):
        with pytest.raises(MTNCloudError, match=error):
            change(1, add_network_ids=[8])
    with pytest.raises(ValidationError, match="distinct"):
        change(1, add_network_ids=[4])
    with pytest.raises(ValidationError, match="data disks"):
        change(1, grow_disks={"root": 20})
    with pytest.raises(MTNCloudError, match="duplicate disks"):
        change(1, add_disks={"data": 10})
    mock_http.put.assert_not_called()


def test_floating_ip_requires_matching_route_and_expected_address(sdk, mock_http):
    routes = {
        "networkRouters": [
            {"id": 1, "interfaces": [CARD], "externalNetwork": {"id": 9, "name": "public"}}
        ]
    }
    attached = vm(externalIp="192.0.2.4")
    mock_http.get.side_effect = [
        vm(),
        routes,
        vm(),
        routes,
        {"data": [{"name": "public", "value": "pool-9"}]},
        attached,
        {"instances": [attached["instance"]]},
        attached,
        attached,
        vm(),
        vm(),
    ]
    vms = sdk.instances
    with pytest.raises(ValidationError, match="route"):
        vms.set_floating_ip(1, pool="other")
    result = vms.set_floating_ip(1, pool="public")
    assert vms.list_floating_ips(project_id=3)[0].address == result.external_ip
    with pytest.raises(ValidationError, match="current"):
        vms.set_floating_ip(1, pool=None)
    assert not vms.set_floating_ip(1, pool=None, expected_ip=result.external_ip).external_ip
    assert not vms.set_floating_ip(1, pool=None).external_ip
    assert mock_http.put.call_count == 2


def test_security_groups_keep_default_and_skip_unchanged_set(sdk, mock_http):
    options = {"data": [{"id": 3, "name": "default"}, {"id": 4, "name": "web"}]}
    after = {"securityGroups": [{"id": 4}, {"id": 3}]}
    mock_http.get.side_effect = [
        vm(),
        options,
        {"securityGroups": []},
        after,
        vm(),
        options,
        after,
        {},
    ]
    for _ in range(2):
        assert set(sdk.instances.set_security_groups(1, ["web"])) == {3, 4}
    mock_http.post.assert_called_once_with(
        "/instances/1/security-groups", json={"securityGroupIds": [3, 4]}
    )
    with pytest.raises(MTNCloudError, match="Incomplete"):
        sdk.instances.security_group_ids(1)


def test_agent_evidence_fallback_and_identity(sdk, mock_http):
    def container(**server):
        return {"container": {"id": 2, "server": server}}

    mock_http.get.side_effect = [
        vm(containerDetails=[{"server": {"agentInstalled": True}}]),
        vm(config={"noAgent": True}),
        vm(),
        container(id=7, agentInstalled=False),
        vm(),
        container(id=7),
        {"server": {"id": 7, "agentInstalled": True}},
        vm(),
        ForbiddenError(),
        vm(),
        NotFoundError(),
        vm(),
        container(id=9),
    ]
    observe = sdk.instances.observe_agent
    assert observe(1).source == "instance"
    assert observe(1).status == "not_requested"
    assert observe(1).status == "not_installed"
    assert observe(1).source == "server"
    assert observe(1).status == "restricted"
    assert observe(1).status == "unverified"
    with pytest.raises(MTNCloudError, match="server identity"):
        observe(1)


def test_network_reference_static_and_dynamic_addresses():
    card = InstanceNetwork.model_validate({"id": "network-4", "ipAddress": "10.0.0.5"})
    assert card.to_api_payload() == {
        "network": {"id": "network-4"},
        "ipAddress": "10.0.0.5",
        "ipMode": "static",
    }
    assert InstanceNetwork(network={"id": 4}, ip_mode="dhcp").to_api_payload()["ipMode"] == "dhcp"
