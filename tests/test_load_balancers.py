"""Protect a replacement health monitor when deleting by pool ID."""

import json
from unittest.mock import MagicMock

import pytest

from mtn_cloud.exceptions import MTNCloudError, NotFoundError
from mtn_cloud.resources.load_balancers import LoadBalancersResource


def test_monitor_delete_does_not_remove_replacement(mock_http: MagicMock) -> None:
    task = {
        "id": 1,
        "code": "lboperate.terraform",
        "visibility": "public",
        "taskType": {"code": "octaviaLbOperations"},
    }
    lb = {
        "id": "lb",
        "provisioning_status": "ACTIVE",
        "pools": [{"id": "pool", "healthmonitor": {"id": "replacement"}}],
    }
    output = json.dumps({"success": True, "action": "read", "result": {"loadbalancer": lb}})
    event = {"processType": {"code": "executeTask"}, "output": output}
    job = {"id": 7, "status": "complete", "process": {"events": [event]}}
    mock_http.post.return_value = {"jobExecution": {"id": 7}}
    mock_http.get.side_effect = [{"tasks": [task]}, {"jobExecution": job}]

    assert LoadBalancersResource(mock_http).delete_health_monitor(4, "lb", "pool", "old")
    mock_http.post.assert_called_once()
    assert mock_http.post.call_args.kwargs["json"]["job"]["customOptions"] == {
        "action": "read",
        "networkId": "4",
        "lbId": "lb",
    }


ACTIVE = {"provisioning_status": "ACTIVE", "admin_state_up": True}
LB = dict(
    ACTIVE, id="lb", name="web", vip_address="10.0.0.4", vip_subnet_id="sub", pools=[], listeners=[]
)
POOL = dict(
    ACTIVE,
    id="pool",
    name="app",
    protocol="HTTP",
    lb_algorithm="ROUND_ROBIN",
    members=[],
    healthmonitor=None,
)
LISTENER = dict(
    ACTIVE,
    id="listener",
    name="tls",
    protocol="TERMINATED_HTTPS",
    protocol_port=443,
    default_pool_id="pool",
    default_tls_container_ref="ref",
    l7policies_expanded=[],
)
MEMBER = dict(
    ACTIVE,
    id="member",
    name="node",
    protocol_port=80,
    weight=1,
    address="10.0.0.1",
    backup=False,
    tags=[],
)
MONITOR = dict(ACTIVE, id="monitor", name="check", type="HTTP", delay=5, timeout=2, max_retries=3)
TARGET = (4, "lb", "pool")


def read(pool=POOL, listener=None, **changes):
    return (
        "read",
        {
            "loadbalancer": LB
            | {"pools": [pool] if pool else [], "listeners": [listener] if listener else []}
            | changes
        },
    )


def inventory(*rows):
    return ("list", {"canManage": True, "total": len(rows), "loadbalancers": rows})


@pytest.fixture
def editor(sdk, mock_http):
    """Queue explicit task replies and verify the order of reads and mutations."""
    replies = []

    def submit(path, *, sensitive, **kwargs):
        assert path == "/tasks/1/execute" and sensitive
        action, result = replies.pop(0)
        assert kwargs["json"]["job"]["customOptions"]["action"] == action
        reply = {"success": True, "action": action, "result": result}
        event = {"processType": {"code": "executeTask"}, "output": json.dumps(reply)}
        job.update(id=7, status="complete", process={"events": [event]})
        return {"jobExecution": {"id": 7}}

    job = {}
    routes = {
        "/tasks": {
            "tasks": [
                {
                    "id": 1,
                    "code": "lboperate.terraform",
                    "visibility": "public",
                    "taskType": {"code": "octaviaLbOperations"},
                }
            ]
        },
        "/job-executions/7": {"jobExecution": job},
        "/networks/4": {"network": {"id": 4, "subnets": [{"id": 2}]}},
        "/subnets/2": {"subnet": {"id": 2, "network": {"id": 4}, "externalId": "sub"}},
        "/networks/routers": {
            "networkRouters": [
                {
                    "id": 3,
                    "interfaces": [{"network": {"id": 4}}],
                    "externalNetwork": {"id": 5, "name": "public"},
                }
            ]
        },
    }
    mock_http.get.side_effect = lambda path, **kw: routes[path]
    mock_http.post.side_effect = submit
    yield sdk.load_balancers, replies
    assert not replies


def created(action, kind, identifier):
    return action, {"steps": [{"kind": kind, "created": True, "id": identifier}]}


def test_vip_placement_and_confirmed_removal(editor):
    api, q = editor
    q.extend(
        [
            ("create", {"loadbalancer": LB}),
            read(None),
            inventory(LB),
            read(None),
            read(None),
            ("loadbalancer-update", {}),
            read(None, name="new"),
            read(None),
            ("delete", {}),
            inventory(),
        ]
    )
    assert api.create("web", network_id=4).vip_subnet_id == "sub"
    assert api.get_by_name("web", network_id=4).vip_address == "10.0.0.4"
    assert api.update(4, "lb", name="new").name == "new"
    assert api.delete(4, "lb")


def test_pool_preserves_protocol_and_refuses_nonempty_removal(editor):
    api, q = editor
    q.extend(
        [
            read(None),
            created("pool-create", "pool", "pool"),
            read(),
            read(),
            ("pool-update", {}),
            read(dict(POOL, lb_algorithm="SOURCE_IP")),
            read(dict(POOL, members=[MEMBER])),
            read(),
            ("pool-delete", {}),
            read(None),
        ]
    )
    assert api.create_pool(4, "lb", name="app", protocol="HTTP").algorithm == "ROUND_ROBIN"
    assert api.update_pool(*TARGET, algorithm="SOURCE_IP").protocol == "HTTP"
    with pytest.raises(ValueError, match="members"):
        api.delete_pool(*TARGET)
    assert api.delete_pool(*TARGET)


def test_member_zero_weight_and_removal(editor):
    api, q = editor
    before = read(dict(POOL, members=[MEMBER]))
    after = read(dict(POOL, members=[dict(MEMBER, weight=0)]))
    q.extend(
        [
            read(),
            created("member-add", "member", "member"),
            before,
            before,
            ("member-update", {}),
            after,
            after,
            ("member-remove", {}),
            read(),
        ]
    )
    assert api.create_member(*TARGET, name="node", address="10.0.0.1", port=80).id == "member"
    assert api.update_member(*TARGET, "member", weight=0).weight == 0
    assert api.delete_member(*TARGET, "member")


def test_monitor_timing_and_parent_constraints(editor):
    api, q = editor
    existing = read(dict(POOL, healthmonitor=MONITOR))
    updated = read(dict(POOL, healthmonitor=dict(MONITOR, delay=6)))
    q.extend(
        [
            read(),
            read(),
            existing,
            read(),
            created("monitor-create", "health monitor", "monitor"),
            existing,
            existing,
            ("monitor-update", {}),
            updated,
            updated,
            ("monitor-delete", {}),
            read(),
        ]
    )

    def add(kind="HTTP", timeout=2):
        return api.create_health_monitor(
            *TARGET, name="check", type=kind, delay=5, timeout=timeout, max_retries=3
        )

    with pytest.raises(ValueError, match="delay"):
        add(timeout=5)
    with pytest.raises(ValueError, match="UDP pool"):
        add("UDP-CONNECT")
    with pytest.raises(ValueError, match="no health monitor"):
        add()
    assert add().id == "monitor"
    assert api.update_health_monitor(*TARGET, "monitor", delay=6).timeout == 2
    assert api.delete_health_monitor(*TARGET, "monitor")


def test_tls_listener_preserves_certificate_and_checks_pool(editor, mock_http):
    api, q = editor
    before = read(listener=LISTENER)
    after = read(listener=dict(LISTENER, admin_state_up=False))
    q.extend(
        [
            read(dict(POOL, protocol="TCP")),
            read(),
            created("listener-create", "listener", "listener"),
            before,
            before,
            ("listener-update", {}),
            after,
            after,
            ("listener-delete", {}),
            read(),
        ]
    )

    def add(ref):
        return api.create_listener(
            4,
            "lb",
            name="tls",
            protocol="TERMINATED_HTTPS",
            port=443,
            default_pool_id="pool",
            tls_certificate_ref=ref,
        )

    with pytest.raises(ValueError, match="TLS"):
        add(None)
    with pytest.raises(ValueError, match="compatible"):
        add("ref")
    assert add("ref").id == "listener"
    assert api.update_listener(4, "lb", "listener", enabled=False).enabled is False
    assert (
        mock_http.post.call_args_list[-2].kwargs["json"]["job"]["customOptions"]["spec"][
            "defaultTlsContainerRef"
        ]
        == "ref"
    )
    assert api.delete_listener(4, "lb", "listener")


def test_policy_append_and_dependency_order(editor):
    api, q = editor
    policy = dict(
        ACTIVE,
        id="policy",
        name="route",
        action="REDIRECT_TO_POOL",
        position=1,
        redirect_pool_id="pool",
        rules_expanded=[
            {"type": "PATH", "compare_type": "STARTS_WITH", "value": "/v1", "admin_state_up": True}
        ],
    )
    before = read(listener=LISTENER)
    after = read(listener=dict(LISTENER, l7policies_expanded=[policy]))
    q.extend(
        [
            before,
            before,
            created("l7policy-create", "l7policy", "policy"),
            after,
            after,
            after,
            ("l7policy-delete", {}),
            before,
        ]
    )

    def add(position):
        return api.create_l7_policy(
            4,
            "lb",
            "listener",
            name="route",
            position=position,
            action="REDIRECT_TO_POOL",
            redirect_pool_id="pool",
            path_prefix="/v1",
        )

    with pytest.raises(ValueError, match="Append"):
        add(2)
    assert add(1).redirect_pool_id == "pool"
    with pytest.raises(ValueError, match="policies"):
        api.delete_listener(4, "lb", "listener")
    assert api.delete_l7_policy(4, "lb", "listener", "policy")


def test_group_membership_requires_matching_ids(editor):
    api, q = editor
    grouped = read(
        dict(POOL, members=[dict(MEMBER, tags=["morpheus:group:7"]), dict(MEMBER, id="other")])
    )
    q.extend(
        [
            read(),
            ("member-add", {}),
            grouped,
            grouped,
            grouped,
            grouped,
            ("member-remove", {}),
            read(),
            read(),
        ]
    )
    target = "instance:7"
    assert api.create_member_group(*TARGET, target=target, port=80)[0].id == "member"
    with pytest.raises(ValueError, match="grouped"):
        api.delete_member(*TARGET, "member")
    with pytest.raises(MTNCloudError, match="membership"):
        api.delete_member_group(*TARGET, target=target, member_ids=["old"])
    assert api.delete_member_group(*TARGET, target=target, member_ids=["member"])
    assert api.delete_member_group(*TARGET, target="cluster:2:worker", member_ids=[])


def test_floating_address_only_releases_original_allocation(editor):
    api, q = editor
    empty = inventory(dict(LB, vip_floating_known=True))
    ip = "192.0.2.1"
    assigned = inventory(dict(LB, vip_floating_known=True, vip_floating=ip))
    q.extend(
        [
            empty,
            ("fip-options", {"floatingIpPools": [{"externalId": "ext", "name": "public"}]}),
            (
                "fip-attach",
                {
                    "floatingip": {
                        "id": "fip",
                        "floating_network_id": "ext",
                        "floating_ip_address": ip,
                    }
                },
            ),
            assigned,
            assigned,
            assigned,
            ("fip-detach", {}),
            empty,
        ]
    )
    assert api.attach_floating_ip(4, "lb", pool_id="ext") == ip
    with pytest.raises(MTNCloudError, match="changed"):
        api.detach_floating_ip(4, "lb", expected_address="192.0.2.2")
    assert api.detach_floating_ip(4, "lb", expected_address=ip)


def test_incomplete_editor_inventory_and_failed_readback(editor):
    api, q = editor
    q.extend(
        [
            inventory(),
            inventory(LB, LB),
            ("list", {"canManage": False}),
            read(provisioning_status="PENDING"),
            read(),
            ("pool-create", {}),
            read(),
            created("pool-create", "pool", "pool"),
            read(provisioning_status="ERROR"),
        ]
    )
    with pytest.raises(NotFoundError):
        api.get_by_name("missing", network_id=4)
    for reason in ("identity", "Incomplete"):
        with pytest.raises(MTNCloudError, match=reason):
            api.list(4)
    with pytest.raises(MTNCloudError, match="PENDING"):
        api.delete(4, "lb")
    for reason in ("confirmed object", "ERROR"):
        with pytest.raises(MTNCloudError, match=reason) as exc:
            api.create_pool(4, "lb", name="app", protocol="HTTP")
        assert exc.value.response["request_id"]


def test_unverifiable_backend_group_cannot_be_removed(editor):
    api, q = editor
    tagged = dict(MEMBER, tags=["morpheus:group:7"])
    q.extend(
        [
            read(dict(POOL, members=None)),
            read(dict(POOL, members=[tagged, tagged])),
            read(dict(POOL, members=[dict(tagged, backup=True)])),
        ]
    )
    for reason in ("inventory", "ambiguous", "consistent"):
        with pytest.raises(MTNCloudError, match=reason):
            api.delete_member_group(*TARGET, target="instance:7", member_ids=["member"])


def test_listener_policy_rejects_unsafe_redirect_and_incomplete_parent(editor):
    api, q = editor

    def redirect(url, **changes):
        args = {
            "name": "redirect",
            "position": 1,
            "host": "app.example.org",
            "action": "REDIRECT_TO_URL",
            "redirect_url": url,
        }
        return api.create_l7_policy(4, "lb", "listener", **(args | changes))

    with pytest.raises(ValueError, match="destination"):
        redirect("https://other.example.org", redirect_pool_id="pool")
    with pytest.raises(ValueError, match="absolute"):
        redirect("relative")
    with pytest.raises(ValueError, match="path prefix"):
        redirect("https://other.example.org", path_prefix="relative")
    q.append(read(listener=dict(LISTENER, l7policies_error="incomplete")))
    with pytest.raises(MTNCloudError, match="policies"):
        redirect("https://other.example.org")


def test_editor_refuses_updates_with_unverified_fields(editor):
    api, q = editor
    q.extend(
        [
            read(None),
            read(dict(POOL, members=[dict(MEMBER, weight=None)])),
            read(dict(POOL, protocol=None)),
            read(pools=[POOL, POOL]),
        ]
    )
    with pytest.raises(MTNCloudError, match="missing"):
        api.update_pool(*TARGET, name="new")
    with pytest.raises(MTNCloudError, match="weight"):
        api.update_member(*TARGET, "member", enabled=False)
    with pytest.raises(MTNCloudError, match="protocol"):
        api.update_pool(*TARGET, enabled=False)
    with pytest.raises(MTNCloudError, match="ambiguous"):
        api.delete_pool(*TARGET)


def test_floating_ip_refuses_incomplete_inventory(editor):
    api, q = editor
    empty = inventory(dict(LB, vip_floating_known=True))
    pool = {"externalId": "ext", "name": "public"}
    q.extend(
        [
            inventory(LB),
            empty,
            ("fip-options", {"floatingIpPools": [pool, pool]}),
            empty,
            ("fip-options", {"floatingIpPools": [pool, dict(pool, externalId="other")]}),
        ]
    )
    with pytest.raises(MTNCloudError, match="public address"):
        api.detach_floating_ip(4, "lb", expected_address="192.0.2.1")
    with pytest.raises(MTNCloudError, match="Duplicate"):
        api.attach_floating_ip(4, "lb", pool_id="ext")
    with pytest.raises(ValueError, match="unambiguous"):
        api.attach_floating_ip(4, "lb", pool_id="ext")
