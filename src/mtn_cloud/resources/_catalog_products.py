"""Translate supported services into their distinct MTN form widgets."""

from __future__ import annotations

from ipaddress import IPv4Address, IPv4Network
from typing import Any

from mtn_cloud.exceptions import MTNCloudError
from mtn_cloud.http import HTTPClient
from mtn_cloud.models.catalog import (
    BoostCacheOrder,
    CatalogPreview,
    ContainerEngineOrder,
    DatabaseOrder,
    KubernetesOrder,
    ManagedDatabaseOrder,
    MessagingOrder,
    MongoDBOrder,
    ServiceOrder,
)
from mtn_cloud.models.network import Network
from mtn_cloud.models.resource_pool import Project
from mtn_cloud.resources._catalog_forms import CatalogForm
from mtn_cloud.resources.security_groups import SecurityGroupsResource

_DATABASES = {
    "mysql": ("MySQLINST01", "mysqlVersion"),
    "postgresql": ("PoSQLINST01", "pgVersion"),
    "mariadb": ("MariaDB2378", "mariadbVersion"),
}


def product(order: ServiceOrder) -> tuple[str, str]:
    """The product code is stable even when the catalog display name changes."""
    if isinstance(order, DatabaseOrder):
        return _DATABASES[order.engine]
    if isinstance(order, MongoDBOrder):
        return "MongoDBINST01", "mongodbVersion"
    if isinstance(order, ManagedDatabaseOrder):
        return "MDBS001", "mysqlVersion" if order.engine == "mysql" else "pgVersion"
    if isinstance(order, BoostCacheOrder):
        return "Valkey01", "valkeyVersion"
    if isinstance(order, MessagingOrder):
        if order.engine == "rabbitmq":
            return "MQS001", "rabbitmqVersion"
        return "kaf01", "kafkaVersion"
    if isinstance(order, KubernetesOrder):
        return "K8S", "cni_provider"
    if isinstance(order, ContainerEngineOrder):
        return "mks", "k8s_version"
    raise TypeError("Expected a supported catalog order.")


def _security_groups(
    http: HTTPClient, project: Project, groups: tuple[str | int, ...]
) -> list[dict[str, int]]:
    if not groups:
        return []
    ids = SecurityGroupsResource(http).resolve_ids(
        groups, cloud_id=project.cloud_id, resource_pool_id=project.id, include_default=True
    )
    if not ids or any(i <= 0 for i in ids):
        raise MTNCloudError("Unable to resolve all project security groups.")
    return [{"id": i} for i in sorted(set(ids))]


def _disks(root: int, data: tuple[int, ...] = ()) -> list[dict[str, Any]]:
    return [
        {"name": "root", "rootVolume": True, "size": root},
        *(
            {"name": f"data-{i}", "rootVolume": False, "size": size}
            for i, size in enumerate(data, start=1)
        ),
    ]


def _cluster_values(
    form: CatalogForm,
    project: Project,
    network: Network,
    order: KubernetesOrder | ContainerEngineOrder,
    values: dict[str, Any],
) -> None:
    if isinstance(order, KubernetesOrder):
        values.update(
            single_node_cluster=order.workers == 0,
            k8s_master_count=order.masters,
            k8s_worker_count=order.workers,
        )
        if order.virtual_ip:
            vip = IPv4Address(order.virtual_ip)
            subnet = IPv4Network(network.cidr or "", strict=False)
            if (
                vip not in subnet
                or vip in (subnet.network_address, subnet.broadcast_address)
                or vip.is_multicast
                or vip.is_loopback
                or vip.is_link_local
                or str(vip) == network.gateway
            ):
                raise ValueError("HA requires a reserved virtual IP in the selected subnet.")
            values["k8s_api_endpoint"] = str(vip)
        if order.workers:
            values["worker_network"] = values["master_network"]
            values["worker_securitygroups"] = values["master_securitygroups"]
    else:
        subnet = IPv4Network(network.cidr or "", strict=False)
        if order.pod_cidr.overlaps(subnet) or order.service_cidr.overlaps(subnet):
            raise ValueError("Cluster ranges must be separate from the selected network.")
        values.update(
            cluster_layout=order.cluster_layout,
            podCidr=str(order.pod_cidr),
            serviceCidr=str(order.service_cidr),
            workerCount=order.workers,
            enableAutoscaler=order.autoscaler_min_nodes is not None,
            wsecuritygroups=_security_groups(form.http, project, order.worker_security_groups)
            or values["securitygroups"],
        )
        if order.autoscaler_min_nodes:
            values.update(
                autoscalerMinNodes=order.autoscaler_min_nodes,
                autoscalerMaxNodes=order.autoscaler_max_nodes,
            )
    if order.workers:
        values["worker_plan"] = order.worker_plan or order.plan
        values["worker_volumes"] = _disks(order.worker_disk or order.root_volume_size)


def configure(
    form: CatalogForm,
    order: ServiceOrder,
    project: Project,
    network: Network,
) -> tuple[CatalogPreview, dict[str, Any]]:
    """Resolve catalog-specific plans and choices, then validate the entire live form."""
    code, version_key = product(order)
    kube = isinstance(order, KubernetesOrder)
    plan_key = "master_plan" if kube else "plan"
    selectors = {plan_key, version_key}
    dependencies: dict[str, str] = {}
    forbidden = {"floatingip", "master_floatingip", "worker_floatingip"}
    disks = _disks(order.root_volume_size, getattr(order, "data_volumes", ()))
    groups = _security_groups(form.http, project, order.security_groups)
    values: dict[str, Any] = {
        "group-vpn": str(project.group_id),
        "cloud": str(project.cloud_id),
        "resourcepool": project.code,
        "name": order.name,
        plan_key: order.plan,
        version_key: order.cni_provider if isinstance(order, KubernetesOrder) else order.version,
        "master_volumes" if kube else "volumes": disks,
        "master_network" if kube else "networks": [
            {"primaryInterface": True, "network": {"id": f"network-{network.id}"}}
        ],
    }
    if groups:
        values["master_securitygroups" if kube else "securitygroups"] = groups
    if isinstance(order, (DatabaseOrder, MongoDBOrder)):
        values["hostCIDRs"] = ", ".join(sorted({str(prefix) for prefix in order.allowed_cidrs}))
        forbidden.update({"dbUsername", "dbName"})
    if isinstance(order, (BoostCacheOrder, MessagingOrder, ManagedDatabaseOrder, MongoDBOrder)):
        values.update(adminUsername=order.admin_username, adminPassword=order.admin_password)

    if isinstance(order, DatabaseOrder):
        values.update(
            makeUserDbOwner=order.user_owns_database,
            requireSSL=order.require_ssl,
            useHostSSL=order.use_host_ssl,
            autoSecurityUpdates=order.auto_security_updates,
        )
        if order.database_name:
            values["dbName"] = order.database_name
        if order.database_user:
            values.update(dbUsername=order.database_user, dbPassword=order.database_password)
        if order.password_expiry_days is not None:
            values["passwordExpiryDays"] = order.password_expiry_days
    elif isinstance(order, MongoDBOrder):
        values.update(
            enableAuth=True,
            mongoUserRole="read",
            requireSSL=True,
            initReplicaSet=False,
            autoSecurityUpdates=True,
        )
    elif isinstance(order, ManagedDatabaseOrder):
        values.update(db_engine=order.engine, no_nodes=order.nodes)
        dependencies[version_key] = "db_engine"
    elif isinstance(order, MessagingOrder):
        if order.engine == "rabbitmq":
            values["msg_engine"] = "rabbit"
            dependencies[version_key] = "msg_engine"
        else:
            forbidden.add("no_nodes")
    elif isinstance(order, (KubernetesOrder, ContainerEngineOrder)):
        _cluster_values(form, project, network, order, values)
        if order.workers:
            selectors.add("worker_plan")
        if isinstance(order, ContainerEngineOrder):
            dependencies[version_key] = "cluster_layout"
            forbidden.update({"defaultRepoAccount", "autoscalerMinNodes", "autoscalerMaxNodes"})

    for selector in dependencies.values():
        if selector not in form.fields or form.fields[selector].type != "select":
            raise ValueError(f"Cannot verify catalog selector {selector}.")
    config = form.validate(
        values, selectors=selectors, dependencies=dependencies, forbidden_defaults=forbidden
    )
    if code == "MQS001":
        nodes = form.fields.get("no_nodes")
        if not nodes or nodes.type != "number" or not nodes.locked or config.get("no_nodes") != 1:
            raise ValueError("RabbitMQ must be locked to one node.")
    preview = CatalogPreview(
        product_id=form.item_id,
        product_code=code,
        name=order.name,
        group_id=project.group_id,
        cloud_id=project.cloud_id,
        project_id=project.id,
        network_id=network.id,
        plan_id=config[plan_key],
        version=None if kube else config[version_key],
        cni_provider=config.get("cni_provider"),
        engine=getattr(order, "engine", None),
        cluster_layout=config.get("cluster_layout"),
        allowed_cidrs=tuple(config["hostCIDRs"].split(", ")) if "hostCIDRs" in values else (),
        worker_security_group_ids=tuple(
            group["id"]
            for group in values.get("wsecuritygroups", values.get("worker_securitygroups", []))
        ),
        volumes_gib=tuple(disk["size"] for disk in disks),
        security_group_ids=tuple(group["id"] for group in groups),
        masters=config.get("k8s_master_count"),
        workers=config.get("workerCount", config.get("k8s_worker_count")),
        worker_plan_id=config.get("worker_plan"),
        worker_disk_gib=config["worker_volumes"][0]["size"] if "worker_volumes" in values else None,
        nodes=config.get("no_nodes"),
    )
    return preview, config
