"""Regression checks for billable workflows and cluster maintenance."""

import pytest

from mtn_cloud.exceptions import ForbiddenError, MTNCloudError, NotFoundError
from mtn_cloud.models.catalog import BoostCacheOrder
from mtn_cloud.resources.kubernetes import KubernetesResource


@pytest.fixture
def cache_order(mock_http):
    product = {
        "id": 9,
        "code": "Valkey01",
        "name": "Cache",
        "type": "workflow",
        "context": "appliance",
        "enabled": True,
    }
    fields = {
        "group-vpn": "group",
        "cloud": "cloud",
        "resourcepool": "resourcePool",
        "name": "text",
        "plan": "select",
        "valkeyVersion": "select",
        "networks": "networkManager",
        "volumes": "diskManager",
        "adminUsername": "text",
        "adminPassword": "password",
    }
    reads = {
        "/groups": {"groups": [{"id": 1, "name": "site", "cloudIds": [2]}]},
        "/options/zonePools": {"data": [{"id": 3, "name": "dev"}]},
        "/instances": {"instances": []},
        "/networks/4": {
            "network": {"id": 4, "site": {"id": 1}, "zone": {"id": 2}, "zonePool": {"id": 3}}
        },
        "/catalog-item-types": {"catalogItemTypes": [product]},
        "/catalog/types/9": {
            "catalogItemType": {
                "id": 9,
                "optionTypes": [
                    {"id": i, "fieldName": k, "type": t}
                    for i, (k, t) in enumerate(fields.items(), 1)
                ],
            }
        },
        "/options/list": {
            "data": [{"name": "Small", "value": 50}, {"name": "Latest", "value": "7"}]
        },
    }
    mock_http.get.side_effect = lambda path, **kwargs: reads[path]
    mock_http.post.return_value = {"order": {"items": []}}
    request = BoostCacheOrder(
        name="cache",
        group="site",
        project="dev",
        network_id=4,
        plan="Small",
        root_volume_size=20,
        version="Latest",
        admin_username="user",
        admin_password=" synthetic ",
    )
    return request, reads


def test_catalog_previews_without_disclosing_credentials_and_never_replays(
    sdk, mock_http, cache_order
):
    request, _ = cache_order
    orders = sdk.catalog_orders
    preview = orders.preview(request)
    mock_http.post.assert_not_called()
    assert preview.plan_id == 50 and preview.version == "7"
    assert "synthetic" not in repr(request) + preview.model_dump_json()
    with (
        pytest.warns(UserWarning, match="unverified"),
        pytest.raises(MTNCloudError, match="unknown"),
    ):
        orders.submit(request, confirm_billable=True, expected=preview)
    mock_http.post.assert_called_once()
    assert "synthetic" not in repr(mock_http.get.call_args_list)
    assert mock_http.post.call_args.kwargs["sensitive"]
    config = mock_http.post.call_args.kwargs["json"]["order"]["items"][0]["config"]
    assert config["adminPassword"] == " synthetic "


def test_kubernetes_upgrade_verifies_target_and_skips_completed_change(mock_http):
    clusters = KubernetesResource(mock_http)
    original = {
        "id": 7,
        "name": "test",
        "type": {"code": "kubernetes-cluster"},
        "uuid": "pinned",
        "managed": True,
        "status": "ok",
        "serviceVersion": "v1",
    }
    updated = {"cluster": {**original, "serviceVersion": "v2"}}
    mock_http.get.side_effect = [
        {"cluster": original},
        {"updateDefinitions": [{"id": 8, "updateVersion": "v2"}]},
        updated,
        updated,
    ]
    mock_http.post.return_value = {"success": True}
    for _ in range(2):
        result = clusters.upgrade(
            7, uuid="pinned", current_version="v1", update_id=8, target_version="v2", confirm=True
        )
        assert result.service_version == "v2"
    mock_http.post.assert_called_once_with(
        "/clusters/7/execute-update", json={"updateDefinitionId": 8}, sensitive=True
    )


ITEM = {
    "id": 10,
    "name": "cache",
    "type": {"id": 9, "code": "Valkey01"},
    "status": "complete",
    "execution": {"id": 11, "status": "success"},
}
CARD = {"network": {"id": 4}}
IP = "10.0.0.2"
VM = {
    "id": 12,
    "name": "cache",
    "cloud": {"id": 2},
    "config": {"resourcePoolId": "pool-3"},
    "status": "running",
    "containers": [1],
    "interfaces": [CARD],
    "ipAddress": IP,
    "containerDetails": [{"server": {"internalIp": IP, "interfaces": [CARD]}}],
}


def job(**fields):
    return {
        "jobExecution": {
            "id": 11,
            "status": "success",
            "process": dict(status="complete", **fields),
        }
    }


@pytest.fixture
def delivery(cache_order):
    request, reads = cache_order
    reads["/networks/4"]["network"]["cidr"] = "10.0.0.0/24"
    reads.update(
        {
            "/catalog/items/10": {"item": ITEM},
            "/job-executions/11": job(
                instanceId=12,
                events=[{"output": 'log\n{bad\n{}\n{"success":true,"instance":{"id":12}}'}],
            ),
            "/instances/12": {"instance": VM},
            "/instances/12/snapshots": {
                "snapshots": [{"id": 7, "status": "complete"}, {"id": 8, "status": "failed"}]
            },
        }
    )
    return request, reads


def test_billable_confirmation_price_policy_and_preview_drift(sdk, cache_order, mock_http):
    request, reads = cache_order
    orders = sdk.catalog_orders
    with pytest.raises(ValueError, match="confirmation"):
        orders.submit(request, confirm_billable=False)
    sdk.config.require_verified_catalog_price = True
    with pytest.raises(ValueError, match="price"):
        orders.submit(request, confirm_billable=True)
    sdk.config.require_verified_catalog_price = False
    preview = orders.preview(request)
    reads["/options/list"]["data"][0]["value"] = 51
    with pytest.raises(ValueError, match="changed"):
        orders.submit(request, confirm_billable=True, expected=preview)
    reads["/instances"]["instances"] = [{"id": 1, "name": "CACHE"}]
    with pytest.raises(ValueError, match="already"):
        orders.preview(request)
    mock_http.post.assert_not_called()


def test_receipt_pins_execution_and_database_vm(sdk, delivery, mock_http):
    request, reads = delivery
    orders = sdk.catalog_orders
    mock_http.post.return_value = {"order": {"items": [{"id": 10}]}}
    with pytest.warns(UserWarning):
        receipt = orders.submit(request, confirm_billable=True)
    with pytest.raises(ValueError, match="verified receipt"):
        orders.delete_vm(receipt, execution_id=11, confirm_instance_id=12)
    assert orders.wait(receipt).instance_id == 12
    assert orders.verify_vm(receipt, execution_id=11).id == 12
    assert (receipt.creation_execution_id, receipt.creation_instance_id) == (11, 12)
    db = orders.database_service(receipt, execution_id=11, include_snapshots=True)
    assert db.provisioning_status == "running" and receipt.initial_instance_ids == (12,)
    assert (db.nodes[0].address, db.nodes[0].recovery_points) == (IP, 1)
    reads["/job-executions/11"] = job(instanceId=13)
    assert orders.database_service(receipt, execution_id=11).provisioning_status == "drifted"
    reads["/catalog/items/10"] = {"item": dict(ITEM, execution={"id": 42})}
    with pytest.raises(MTNCloudError, match="Original workflow"):
        orders.inspect(receipt)
    mock_http.post.assert_called_once()
    mock_http.delete.assert_not_called()


def test_order_rejection_retains_request_id_without_retry(sdk, cache_order, mock_http):
    mock_http.post.side_effect = MTNCloudError("private", status_code=400, request_id="ref")
    with pytest.warns(UserWarning), pytest.raises(MTNCloudError, match="rejected") as exc:
        sdk.catalog_orders.submit(cache_order[0], confirm_billable=True)
    assert exc.value.request_id == "ref" and "private" not in str(exc.value)
    mock_http.post.assert_called_once()


def test_order_status_reconciles_job_evidence(sdk, mock_http, immediate_polling):
    orders = sdk.catalog_orders
    detail = {"item": ITEM}
    mock_http.get.side_effect = [
        NotFoundError("pending"),
        {"item": {"id": 10}},
        detail,
        job(clusterId=5),
        detail,
        job(events=[{"instanceId": 4, "output": '{"success":false}'}]),
        detail,
        ForbiddenError(),
        detail,
        {"item": dict(ITEM, status="failed")},
        NotFoundError("hidden"),
    ]
    assert orders.wait(10).cluster_id == 5
    assert orders.inspect(10).provisioning_status == "failed"
    with pytest.raises(MTNCloudError, match="unverified"):
        orders.wait(10)
    with pytest.raises(MTNCloudError, match="execution"):
        orders.inspect(10, execution_id=12)
    with pytest.raises(MTNCloudError, match="failed"):
        orders.wait(10)


def test_inventory_search_and_exact_lookup(sdk, mock_http):
    orders = sdk.catalog_orders
    rows = {
        "items": [
            ITEM,
            dict(ITEM, id=2, type=None),
            dict(ITEM, id=3, status="pending"),
            dict(ITEM, id=4, execution=None),
        ]
    }
    mock_http.get.side_effect = [rows, rows, {"items": []}, {"items": [ITEM]}, {"item": ITEM}]
    assert [
        o.id for o in orders.search(item_id=9, status="Complete", execution_status="Success")
    ] == [10]
    with pytest.raises(ValueError, match="Ambiguous"):
        orders.get_by_name("cache")
    with pytest.raises(NotFoundError):
        orders.get_by_name("missing")
    assert orders.get_by_name("cache").id == 10


def test_catalog_fallback_and_dependent_options(sdk, cache_order, mock_http):
    _, reads = cache_order
    catalog = sdk.catalog
    assert catalog.get(9).code == "Valkey01"
    assert "plan" in {f.name for f in catalog.fields(9)}
    options = catalog.options(
        item_name="Cache",
        field="plan",
        group="site",
        project="dev",
        form_values={"valkeyVersion": "7"},
    )
    assert options[0].value == "50"
    params = mock_http.get.call_args.kwargs["params"]
    assert (
        params["config.customOptions.valkeyVersion"] == "7" and params["resourcepool"] == "pool-3"
    )
    with pytest.raises(ValueError, match="choices"):
        catalog.options(
            item_code="Valkey01", field="plan", form_values={"adminPassword": "private"}
        )
    products = reads["/catalog-item-types"]
    products["catalogItemTypes"].append({"id": 10, "name": "Cache", "type": "workflow"})
    mock_http.get.side_effect = [ForbiddenError(), products, products, products]
    assert [x.id for x in catalog.search(item_type="Workflow")] == [9, 10]
    with pytest.raises(ValueError, match="Ambiguous"):
        catalog.get_by_name("Cache")
    with pytest.raises(NotFoundError):
        catalog.get_by_code("missing")


def test_managed_database_cross_checks_tiers_and_delivery(sdk, delivery):
    _, reads = delivery
    reads["/catalog/items/10"] = {"item": dict(ITEM, type={"id": 9, "code": "MDBS001"})}
    reads["/catalog-item-types"]["catalogItemTypes"][0]["code"] = "MDBS001"
    reads["/job-executions/11"] = job(appId=20)
    app = {
        "id": 20,
        "name": "db",
        "status": "running",
        "instances": [{"id": 12}],
        "appTiers": [{"tier": {"name": "primary"}, "appInstances": [{"instance": {"id": 12}}]}],
    }
    reads["/apps/20"] = {"app": app}
    reads["/apps"] = {"apps": [app]}
    assert sdk.apps.search()[0] == sdk.apps.get(20)
    assert sdk.apps.observe(order_id=10, execution_id=11).delivery == "running"

    def service(**changes):
        args = {
            "product": "managed_database",
            "name": "db",
            "network_id": 4,
            "node_count": 1,
            "execution_id": 11,
        }
        return sdk.catalog_orders.database_service(10, **(args | changes))

    assert service().nodes[0].tier == "primary"
    assert service(node_count=2).provisioning_status == "pending"
    assert service(expected_ids=[13]).provisioning_status == "drifted"
    with pytest.raises(MTNCloudError, match="application link"):
        service(app_id=21)
    app["instances"] = []
    with pytest.raises(MTNCloudError, match="disagrees"):
        sdk.apps.observe(20)


def test_app_partial_membership_and_drift(sdk, mock_http):
    app = {"app": {"id": 20, "status": "running", "instances": [{"id": 12}]}}
    mock_http.get.side_effect = [
        app,
        NotFoundError("missing"),
        app,
        {"instance": dict(VM, interfaces=[], containerDetails=[])},
        app,
        {"instance": VM},
    ]
    assert sdk.apps.observe(20).delivery == "pending"
    assert sdk.apps.observe(20).delivery == "unverified"
    report = sdk.apps.observe(20, expected_ids=[13], network_id=8)
    assert report.added == [12] and report.missing == [13]


def test_standalone_database_refuses_unverified_node(sdk, delivery):
    _, reads = delivery

    def service(**changes):
        args = {"product": "boost_cache", "name": "cache", "network_id": 4, "execution_id": 11}
        return sdk.catalog_orders.database_service(10, **(args | changes))

    with pytest.raises(ValueError, match="node_count"):
        service(node_count=1)
    with pytest.raises(ValueError, match="distinct"):
        service(expected_ids=[12, 12])
    reads["/instances/12"] = {"instance": dict(VM, status="failed")}
    assert service().provisioning_status == "failed"
    reads["/instances/12"] = {"instance": dict(VM, ipAddress="10.0.0.5")}
    with pytest.raises(MTNCloudError, match="single database"):
        service()
    reads["/instances/12"] = {"instance": VM}
    reads["/networks/4"]["network"]["cidr"] = "10.1.0.0/24"
    with pytest.raises(MTNCloudError, match="private address"):
        service()


@pytest.fixture
def product_form(delivery):
    _, reads = delivery
    reads["/options/zoneSecurityGroup"] = {
        "data": [{"id": 1, "name": "default"}, {"id": 2, "name": "web"}]
    }
    reads["/clusters"] = {"clusters": []}
    reads["/apps"] = {"apps": []}

    def configure(code, fields):
        reads["/catalog-item-types"]["catalogItemTypes"][0]["code"] = code
        rows = reads["/catalog/types/9"]["catalogItemType"]["optionTypes"]
        del rows[4:]
        for kind, keys in fields.items():
            rows.extend(
                {"id": i, "fieldName": k, "type": kind}
                for i, k in enumerate(keys.split(), len(rows) + 1)
            )
        return rows

    return configure


BASE = {
    "name": "demo",
    "network_id": 4,
    "plan": "Small",
    "root_volume_size": 20,
    "group": "site",
    "project": "dev",
}


def test_database_options_and_secret_source(sdk, product_form, monkeypatch, mock_http):
    from mtn_cloud.models.catalog import DatabaseOrder

    product_form(
        "MySQLINST01",
        {
            "select": "mysqlVersion plan",
            "networkManager": "networks",
            "diskManager": "volumes",
            "text": "hostCIDRs dbName dbUsername",
            "password": "dbPassword",
            "checkbox": "makeUserDbOwner requireSSL useHostSSL autoSecurityUpdates",
            "number": "passwordExpiryDays",
        },
    )
    fields = dict(
        BASE,
        engine="mysql",
        version="Latest",
        database_user="app",
        database_name="test",
        user_owns_database=True,
        password_expiry_days=30,
        data_volumes=[50],
    )
    key = "MTN_CLOUD_MYSQL_PASSWORD_TEST"
    monkeypatch.setenv(key, "private")

    def order(cidr):
        return DatabaseOrder.from_env(**fields, password_env=key, allowed_cidrs=[cidr])

    with pytest.raises(ValueError, match="explicit"):
        order("10.1.0.1")
    with pytest.raises(ValueError, match="prefixes"):
        order("0.0.0.0/0")
    request = order("10.0.0.1/32")
    preview = sdk.catalog_orders.preview(request)
    assert preview.allowed_cidrs == ("10.0.0.1/32",) and preview.volumes_gib == (20, 50)
    assert "private" not in repr(request) + repr(mock_http.get.call_args_list)


def test_kubernetes_ha_preview_validates_virtual_ip(sdk, product_form):
    from mtn_cloud.models.catalog import KubernetesOrder

    product_form(
        "K8S",
        {
            "select": "master_plan worker_plan cni_provider",
            "number": "k8s_master_count k8s_worker_count",
            "checkbox": "single_node_cluster",
            "text": "k8s_api_endpoint",
            "networkManager": "master_network worker_network",
            "diskManager": "master_volumes worker_volumes",
            "securityGroup": "master_securitygroups worker_securitygroups",
        },
    )

    def request(vip):
        return KubernetesOrder(
            **BASE,
            masters=3,
            workers=2,
            security_groups=["web"],
            cni_provider="Latest",
            virtual_ip=vip,
        )

    with pytest.raises(ValueError, match="HA"):
        request(None)
    with pytest.raises(ValueError, match="subnet"):
        sdk.catalog_orders.preview(request("10.1.0.5"))
    preview = sdk.catalog_orders.preview(request("10.0.0.5"))
    assert preview.worker_security_group_ids == (1, 2) and preview.worker_plan_id == 50
    assert preview.worker_disk_gib == 20 and preview.cni_provider == "7"


def test_container_ranges_and_autoscaler(sdk, product_form, delivery):
    from mtn_cloud.models.catalog import ContainerEngineOrder

    product_form(
        "mks",
        {
            "select": "plan worker_plan cluster_layout k8s_version",
            "text": "podCidr serviceCidr",
            "number": "workerCount autoscalerMinNodes autoscalerMaxNodes",
            "checkbox": "enableAutoscaler",
            "networkManager": "networks",
            "diskManager": "volumes worker_volumes",
            "securityGroup": "securitygroups wsecuritygroups",
        },
    )
    delivery[1]["/options/list"]["data"].append({"name": "Single", "value": "single"})

    def request(pod):
        return ContainerEngineOrder(
            **BASE,
            workers=2,
            security_groups=["web"],
            version="Latest",
            cluster_layout="single",
            pod_cidr=pod,
            service_cidr="10.2.0.0/16",
            autoscaler_min_nodes=1,
            autoscaler_max_nodes=3,
        )

    with pytest.raises(ValueError, match="overlap"):
        request("10.2.0.0/24")
    with pytest.raises(ValueError, match="separate"):
        sdk.catalog_orders.preview(request("10.0.0.0/16"))
    assert sdk.catalog_orders.preview(request("10.1.0.0/16")).cluster_layout == "single"


def test_form_conditions_and_limits(mock_http):
    from mtn_cloud.resources._catalog_forms import CatalogForm

    fields = [
        {"fieldName": "enabled", "type": "checkbox"},
        {"fieldName": "mode", "type": "text", "defaultValue": "ha", "verifyPattern": "^ha$"},
        {
            "fieldName": "count",
            "type": "number",
            "minVal": 1,
            "maxVal": 3,
            "required": True,
            "visibleOnCode": "matchAll::enabled,mode:(ha|single)",
        },
    ]
    mock_http.get.return_value = {
        "catalogItemType": {"id": 1, "form": {"fieldGroups": [{"options": fields}]}}
    }
    form = CatalogForm(mock_http, 1)
    assert form.validate({}) == {"enabled": "off", "mode": "ha"}
    with pytest.raises(ValueError, match="inactive"):
        form.validate({"count": 2})
    with pytest.raises(ValueError, match="required"):
        form.validate({"enabled": True})
    with pytest.raises(ValueError, match="range"):
        form.validate({"enabled": True, "count": 4})
    with pytest.raises(ValueError, match="pattern"):
        form.validate({"mode": "bad"})
    with pytest.raises(ValueError, match="default"):
        form.validate({}, forbidden_defaults={"mode"})
    assert form.validate({"enabled": "yes", "count": "2"})["count"] == 2


def test_messaging_selector_requires_locked_node_count(product_form, delivery, sdk):
    from mtn_cloud.models.catalog import MessagingOrder

    fields = product_form(
        "MQS001",
        {
            "select": "plan msg_engine rabbitmqVersion",
            "networkManager": "networks",
            "diskManager": "volumes",
            "text": "adminUsername",
            "password": "adminPassword",
        },
    )
    fields.append(
        {"fieldName": "no_nodes", "type": "number", "defaultValue": "1", "isLocked": True}
    )
    reads = delivery[1]
    reads["/options/list"]["data"].append({"name": "Rabbit", "value": "rabbit"})
    args = dict(
        BASE, engine="rabbitmq", version="Latest", admin_username="app", admin_password="test"
    )
    request = MessagingOrder(**args)
    assert sdk.catalog_orders.preview(request).nodes == 1
    fields[-1]["isLocked"] = False
    with pytest.raises(ValueError, match="locked"):
        sdk.catalog_orders.preview(request)
    with pytest.raises(ValueError, match="Kafka"):
        MessagingOrder(**dict(args, engine="kafka"))


def test_managed_database_preview_resolves_engine_and_checks_duplicate_app(
    sdk, product_form, delivery
):
    from mtn_cloud.models.catalog import ManagedDatabaseOrder

    fields = product_form(
        "MDBS001",
        {
            "select": "plan db_engine pgVersion",
            "networkManager": "networks",
            "diskManager": "volumes",
            "text": "adminUsername",
            "password": "adminPassword",
            "number": "no_nodes",
            "securityGroup": "securitygroups",
        },
    )
    reads = delivery[1]
    reads["/options/list"]["data"].append({"name": "Postgres", "value": "postgres"})
    request = ManagedDatabaseOrder(
        **BASE,
        engine="postgres",
        nodes=3,
        security_groups=["web"],
        version="Latest",
        admin_username="app",
        admin_password="test",
    )
    assert sdk.catalog_orders.preview(request).nodes == 3
    fields[:] = [field for field in fields if field["fieldName"] != "db_engine"]
    with pytest.raises(ValueError, match="selector"):
        sdk.catalog_orders.preview(request)
    reads["/apps"] = {"apps": [{"id": 3, "name": "DEMO"}]}
    with pytest.raises(ValueError, match="Application name"):
        sdk.catalog_orders.preview(request)


def test_catalog_link_drift_blocks_delete(sdk, delivery, mock_http):
    request, reads = delivery
    orders = sdk.catalog_orders
    mock_http.post.return_value = {"order": {"items": [{"id": 10}]}}
    with pytest.warns(UserWarning):
        receipt = orders.submit(request, confirm_billable=True)
    orders.verify_vm(receipt, execution_id=11)
    reads["/job-executions/11"] = job(instanceId=13)
    reads["/instances/13"] = {"instance": dict(VM, id=13)}
    with pytest.raises(MTNCloudError, match="VM changed"):
        orders.delete_vm(receipt, execution_id=11, confirm_instance_id=12)
    reads["/job-executions/11"] = job(instanceId=12)
    reads["/instances/12"] = {"instance": dict(VM, containers=[1, 2])}
    with pytest.raises(MTNCloudError, match="server count"):
        orders.delete_vm(receipt, execution_id=11, confirm_instance_id=12)
    mock_http.delete.assert_not_called()
