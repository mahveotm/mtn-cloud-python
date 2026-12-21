"""Product discovery, billable workflow submission and receipt-bound inventory."""

from __future__ import annotations

import json
import math
import warnings
from builtins import list as builtin_list
from collections.abc import Iterable, Sequence
from ipaddress import IPv4Address, IPv4Network
from typing import Any, TypeGuard
from weakref import WeakValueDictionary

from pydantic import SecretStr

from mtn_cloud.exceptions import ForbiddenError, MTNCloudError, NotFoundError, ValidationError
from mtn_cloud.http import HTTPClient, price_policy_message
from mtn_cloud.models.catalog import (
    App,
    AppMember,
    AppObservation,
    CatalogField,
    CatalogItem,
    CatalogOption,
    CatalogOrder,
    CatalogPreview,
    CatalogReceipt,
    ContainerEngineOrder,
    DatabaseNode,
    DatabaseService,
    KubernetesOrder,
    ManagedDatabaseOrder,
    MessagingOrder,
    ServiceOrder,
)
from mtn_cloud.models.instance import Instance
from mtn_cloud.models.network import Network
from mtn_cloud.models.recovery import RecoveryPolicy
from mtn_cloud.models.snapshot import Snapshot
from mtn_cloud.resources._catalog_forms import CatalogForm
from mtn_cloud.resources._catalog_products import configure, product
from mtn_cloud.resources._compute import network_ids, project_network
from mtn_cloud.resources._defaults import scope_defaults
from mtn_cloud.resources.base import BaseResource, wait_for
from mtn_cloud.resources.instances import InstancesResource
from mtn_cloud.resources.networks import NetworksResource
from mtn_cloud.resources.projects import ProjectsResource, resolve_cloud, resolve_group

_FAILED = {"failed", "failure", "error", "cancelled", "canceled", "rejected", "denied"}
_COMPLETE = {"success", "complete", "completed"}
_DATABASE_CODES = {
    "mysql": "MySQLINST01",
    "postgres": "PoSQLINST01",
    "postgresql": "PoSQLINST01",
    "mariadb": "MariaDB2378",
    "mongodb": "MongoDBINST01",
    "boost_cache": "Valkey01",
    "managed_database": "MDBS001",
}
_STANDALONE_DB = set(_DATABASE_CODES.values()) - {"MDBS001"}
# Only for inspecting existing receipts on customer catalogs where *all* codes
# are hidden. Never select a purchase by these aliases.
_CUSTOMER_NAMES = {
    "MySQLINST01": ("MTN MySQL Server", "MTN SQL Database - MySQL", "MTN MySQL"),
    "PoSQLINST01": (
        "MTN PostgreSQL Server",
        "MTN SQL Database · PostgreSQL",
        "MTN SQL Database - PostgreSQL",
        "MTN PostgreSQL",
    ),
    "MariaDB2378": ("MTN MariaDB Server", "MTN SQL Database - MariaDB", "MTN MariaDB"),
    "MongoDBINST01": ("MTN MongoDB Server",),
    "Valkey01": ("MTN Boost Cache",),
    "MDBS001": ("MTN Database Service",),
}


def _positive(value: Any) -> TypeGuard[int]:
    return type(value) is int and value > 0


def _unique(rows: Iterable[CatalogItem]) -> CatalogItem:
    matches = list(rows)
    if not matches:
        raise NotFoundError("No matching product in the visible catalog.")
    if len(matches) > 1:
        raise ValueError("Ambiguous catalog product. Select a unique item ID.")
    return matches[0]


class _CatalogInstances(InstancesResource):
    # Catalog-provisioned VM configuration can include credentials and task output.
    _sensitive = True


class _CustomerCatalog(BaseResource[CatalogItem]):
    _sensitive = True
    _path = "/catalog/types"
    _model = CatalogItem
    _name = "catalog item"
    _list_key = "catalogItemTypes"
    _item_key = "catalogItemType"


class CatalogResource(_CustomerCatalog):
    """Discover catalog products, fields and dependent choices using GET requests."""

    _path = "/catalog-item-types"

    def list(
        self,
        max_results: int | None = None,
        offset: int = 0,
        sort: str | None = None,
        direction: str | None = None,
        phrase: str | None = None,
        **filters: Any,
    ) -> builtin_list[CatalogItem]:
        """Use the customer view if the administrative catalog is unavailable."""
        try:
            return super().list(max_results, offset, sort, direction, phrase, **filters)
        except (ForbiddenError, NotFoundError):
            return _CustomerCatalog(self._http).list(
                max_results, offset, sort, direction, phrase, **filters
            )

    def search(
        self, *, item_type: str | None = None, name_regex: str | None = None
    ) -> builtin_list[CatalogItem]:
        """Match across every page and return products in name and ID order."""
        items = self.iter_all(name_regex=name_regex)
        return sorted(
            (
                item
                for item in items
                if item_type is None or (item.type or "").casefold() == item_type.casefold()
            ),
            key=lambda item: (item.name, item.id),
        )

    def get(self, item_id: int) -> CatalogItem:
        if not _positive(item_id):
            raise ValueError("A positive product ID is required.")
        return _unique(item for item in self.iter_all() if item.id == item_id)

    def get_by_name(self, name: str) -> CatalogItem:
        return _unique(item for item in self.iter_all() if item.name == name)

    def get_by_code(self, code: str) -> CatalogItem:
        if not code:
            raise ValueError("A product code is required.")
        return _unique(item for item in self.iter_all() if item.code == code)

    def fields(self, item_id: int) -> builtin_list[CatalogField]:
        """List fields from both flat and grouped forms, without defaults."""
        fields = CatalogForm(self._http, item_id).fields.values()
        return sorted(fields, key=lambda f: (f.display_order or 0, f.name))

    def options(
        self,
        item_id: int | None = None,
        field: str = "",
        *,
        item_code: str | None = None,
        item_name: str | None = None,
        group: str | int | None = None,
        cloud_id: int | None = None,
        project: str | int | None = None,
        form_values: dict[str, str] | None = None,
    ) -> builtin_list[CatalogOption]:
        """Pass only public select, radio or checkbox dependencies in form_values."""
        if not field.strip() or sum(x is not None for x in (item_id, item_code, item_name)) != 1:
            raise ValueError("Specify a field and exactly one product ID, code or name.")
        if item_code is not None:
            item_id = self.get_by_code(item_code).id
        elif item_name is not None:
            item_id = self.get_by_name(item_name).id
        if not _positive(item_id):
            raise ValueError("Expected a positive product ID.")
        form = CatalogForm(self._http, item_id)
        placement = {}
        group_keys = [f.name for f in form.fields.values() if f.type == "group"]
        if group_keys:
            scope = scope_defaults(
                self._http, group=group, cloud_id=cloud_id, resource_pool=project
            )
            group, cloud_id, project = scope.group, scope.cloud_id, scope.resource_pool
        if group is not None:
            if len(group_keys) != 1:
                raise ValueError("Could not determine a unique group field for this product.")
            if project is not None:
                pool = ProjectsResource(self._http).get(project, group=group, cloud_id=cloud_id)
                group_id, cloud_id = pool.group_id, pool.cloud_id
                placement["resourcepool"] = pool.code
            else:
                selected = resolve_group(self._http, group)
                group_id, cloud_id = selected.id, resolve_cloud(selected, cloud_id)
            placement.update({group_keys[0]: str(group_id), "cloud": str(cloud_id)})
        elif project is not None or cloud_id is not None:
            raise ValueError("Specify the group for this cloud or project.")
        if form_values and not all(isinstance(v, str) for v in form_values.values()):
            raise ValueError("Use nonempty option strings for form_values.")
        return form.options(field, placement=placement, dependencies=form_values or {})


def _process_outcome(order: CatalogOrder, job: dict[str, Any]) -> None:
    """Take only structured links from completed processes. Never return task output."""
    process = job.get("process") or {}
    statuses = {(row.get("status") or "").lower() for row in (job, process)}
    if statuses & _FAILED:
        order.outcome = "failed"
    instances = set()
    for event in process.get("events") or []:
        if (event.get("status") or "").lower() in _FAILED:
            order.outcome = "failed"
            order.price_policy_issue = (
                order.price_policy_issue
                or price_policy_message(event.get("error"))
                or price_policy_message(event.get("output"))
                or None
            )
        if _positive(event.get("instanceId")):
            instances.add(event["instanceId"])
        # Some failed provisioning calls are embedded in successful task logs.
        for line in (event.get("output") or "").splitlines():
            if not line.strip().startswith("{"):
                continue
            try:
                result = json.loads(line)
            except ValueError:
                continue
            if not isinstance(result, dict) or "success" not in result:
                continue
            if str(result["success"]).lower() in {"false", "off", "no", "0"}:
                order.outcome = "failed"
                order.price_policy_issue = (
                    order.price_policy_issue
                    or price_policy_message(result.get("msg"))
                    or price_policy_message(json.dumps(result.get("errors")))
                    or None
                )
                return
            vm = result.get("instance")
            if isinstance(vm, dict) and _positive(vm.get("id")):
                instances.add(vm["id"])
    if statuses <= _COMPLETE and order.outcome == "complete":
        app, cluster, vm_id = (process.get(k) for k in ("appId", "clusterId", "instanceId"))
        if _positive(app) and not cluster:
            order.app_id = app
        elif _positive(cluster) and not app:
            order.cluster_id = cluster
        elif _positive(vm_id) and not app and not cluster and instances <= {vm_id}:
            order.instance_id = vm_id


class CatalogOrderResource(BaseResource[CatalogOrder]):
    """Submit one supported appliance workflow and keep its inventory receipt."""

    _sensitive = True
    _path = "/catalog/items"
    _model = CatalogOrder
    _name = "catalog order"
    _list_key = "items"
    _item_key = "item"

    def __init__(self, http: HTTPClient) -> None:
        super().__init__(http)
        self._issued: WeakValueDictionary[int, CatalogReceipt] = WeakValueDictionary()

    def _workflow(self, code: str) -> tuple[CatalogItem, CatalogForm]:
        products = list(CatalogResource(self._http).iter_all())
        item = _unique(row for row in products if row.code == code)
        if not item.enabled or item.type != "workflow" or item.context != "appliance":
            raise ValueError("The product is not an enabled appliance workflow.")
        if any(p.id != item.id and p.name.casefold() == item.name.casefold() for p in products):
            raise ValueError("Cannot safely submit a workflow with an ambiguous display name.")
        return item, CatalogForm(self._http, item.id)

    def _prepare(self, order: ServiceOrder) -> tuple[CatalogItem, CatalogPreview, dict[str, Any]]:
        code, _ = product(order)
        scope = scope_defaults(
            self._http, group=order.group, cloud_id=order.cloud_id, resource_pool=order.project
        )
        if scope.group is None or scope.resource_pool is None:
            raise ValueError("Catalog orders require a group and project.")
        pool = ProjectsResource(self._http).get(
            scope.resource_pool, group=scope.group, cloud_id=scope.cloud_id
        )
        if pool.code != f"pool-{pool.id}":
            raise ValueError("Cannot confirm the provisioning code for this project.")
        network = project_network(
            self._http, order.network_id, pool.group_id, pool.cloud_id, pool.id
        )
        name = order.name.casefold()
        for vm in _CatalogInstances(self._http).iter_all():
            if (vm.name or "").casefold() == name and vm.project_id in (None, pool.id):
                raise ValueError("Instance name already in use. Check the catalog before ordering.")
        if isinstance(order, (ManagedDatabaseOrder, MessagingOrder)):
            if any((a.name or "").casefold() == name for a in AppsResource(self._http).iter_all()):
                raise ValueError("Application name already in use.")
        if isinstance(order, (KubernetesOrder, ContainerEngineOrder)):
            from mtn_cloud.resources.kubernetes import KubernetesResource

            if any(
                (k.name or "").casefold() == name for k in KubernetesResource(self._http).iter_all()
            ):
                raise ValueError("Cluster name already in use.")
        item, form = self._workflow(code)
        preview, values = configure(form, order, pool, network)
        return item, preview, values

    def preview(self, order: ServiceOrder) -> CatalogPreview:
        """Resolve placement and validate live options without placing an order."""
        return self._prepare(order)[1]

    def submit(
        self, order: ServiceOrder, *, confirm_billable: bool, expected: CatalogPreview | None = None
    ) -> CatalogReceipt:
        """Submit once. Persist the returned receipt before waiting for execution."""
        if confirm_billable is not True:
            raise ValueError("Catalog orders incur charges. Explicit confirmation is required.")
        if self._http.config.require_verified_catalog_price:
            raise ValueError("This catalog cannot provide a verified price. Purchase blocked.")
        self._http.require_verified_https()
        item, preview, values = self._prepare(order)
        if expected is not None and expected != preview:
            raise ValueError("The resolved order changed since preview. Review it before ordering.")
        warnings.warn(
            "The catalog price is unverified. This order can incur charges.",
            UserWarning,
            stacklevel=2,
        )
        item_id = self._post_order(item, values)
        receipt = CatalogReceipt(id=item_id, **preview.model_dump())
        self._issued[receipt.id] = receipt
        return receipt

    def _submit_workflow(self, code: str, config: dict[str, Any]) -> int:
        """Internal networking workflows have their own membership readbacks."""
        if code not in {"pcx-peer", "sgr-rules"}:
            raise ValueError("Unknown networking workflow.")
        item, form = self._workflow(code)
        return self._post_order(item, form.validate(config))

    def _post_order(self, item: CatalogItem, values: dict[str, Any]) -> int:
        if self._http.config.placement_policy is not None:
            raise ValueError("Placement policy cannot verify catalog workflow destinations.")
        config = {
            key: value.get_secret_value() if isinstance(value, SecretStr) else value
            for key, value in values.items()
        }
        entry = {"type": {"name": item.name}, "context": item.context, "config": config}
        try:
            response = self._http.post(
                "/catalog/orders", json={"order": {"items": [entry]}}, sensitive=True
            )
        except MTNCloudError as exc:
            status = exc.status_code
            rejected = status is not None and 400 <= status < 500 and status != 408
            reason = "rejected" if rejected else "outcome unknown"
            advice = (
                exc.message
                if exc.message.startswith("MTN price policy")
                else "Check Catalog > Inventory before retrying."
            )
            raise MTNCloudError(
                f"Catalog order {reason}. {advice}",
                status_code=status,
                request_id=exc.request_id,
            ) from None
        order = response.get("order")
        rows = order.get("items") if isinstance(order, dict) else None
        if isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict):
            if _positive(rows[0].get("id")):
                return int(rows[0]["id"])
        raise MTNCloudError(
            "Catalog order outcome unknown. Check Catalog > Inventory before retrying."
        )

    def search(
        self,
        *,
        item_id: int | None = None,
        status: str | None = None,
        execution_status: str | None = None,
        name_regex: str | None = None,
    ) -> list[CatalogOrder]:
        """Filter all visible inventory locally, then sort by name and order ID."""
        if item_id is not None and not _positive(item_id):
            raise ValueError("Expected a positive product ID.")
        orders = []
        for row in self.iter_all(name_regex=name_regex):
            if item_id is not None and (not row.type or row.type.id != item_id):
                continue
            if status is not None and (row.status or "").casefold() != status.casefold():
                continue
            if execution_status is not None and (
                not row.execution
                or (row.execution.status or "").casefold() != execution_status.casefold()
            ):
                continue
            orders.append(row)
        return sorted(orders, key=lambda item: (item.name or "", item.id))

    def get_by_name(self, name: str) -> CatalogOrder:
        """Resolve a unique inventory name and recheck it against the current detail."""
        if not name.strip():
            raise ValueError("Expected a nonempty order name.")
        matches = [item.id for item in self.iter_all() if item.name == name]
        if not matches:
            raise NotFoundError("No catalog order matches this name.")
        if len(matches) != 1:
            raise ValueError("Ambiguous catalog order. Select by inventory ID.")
        detail = self.get(matches[0])
        if detail.name != name:
            raise MTNCloudError("Catalog order name changed during lookup.")
        return detail

    def get(self, order_id: int) -> CatalogOrder:
        """Read an inventory receipt by item ID, including failed purchases."""
        if not _positive(order_id):
            raise ValueError("A positive inventory item ID is required.")
        item = super().get(order_id)
        if item.id != order_id:
            raise MTNCloudError("Receipt returned a different inventory ID.")
        return item

    def inspect(
        self, order_id: int | CatalogReceipt, *, execution_id: int | None = None
    ) -> CatalogOrder:
        """Observe execution and provisioning errors without assuming service readiness."""
        receipt = order_id if isinstance(order_id, CatalogReceipt) else None
        item = self.get(order_id.id if isinstance(order_id, CatalogReceipt) else order_id)
        if receipt and (
            not item.type
            or item.type.id != receipt.product_id
            or item.type.code
            and item.type.code != receipt.product_code
        ):
            raise MTNCloudError("Receipt product changed. Inspect the original order.")
        if execution_id is not None and (
            not _positive(execution_id) or item.execution_id != execution_id
        ):
            raise MTNCloudError("Catalog execution changed or disappeared.")
        if receipt and (receipt.product_code == "K8S" or self._issued.get(receipt.id) is receipt):
            if receipt._execution is not None and receipt._execution != item.execution_id:
                raise MTNCloudError("Original workflow execution changed or disappeared.")
            if _positive(item.execution_id):
                receipt._execution = item.execution_id
        item.instance_id = item.app_id = item.cluster_id = None
        item.price_policy_issue = None
        status = (item.execution.status or "").lower() if item.execution else ""
        if (item.status or "").lower() in _FAILED or status in _FAILED:
            item.outcome = "failed"
        elif status in _COMPLETE:
            item.outcome = "complete"
        else:
            item.outcome = "pending"
            return item
        if item.execution_id and item.execution_id > 0:
            try:
                job = self._http.get(f"/job-executions/{item.execution_id}", sensitive=True).get(
                    "jobExecution"
                )
            except MTNCloudError as exc:
                if item.outcome != "failed" and not isinstance(
                    exc, (ForbiddenError, NotFoundError)
                ):
                    raise
                job = None
            if isinstance(job, dict) and job.get("id") == item.execution_id:
                _process_outcome(item, job)
                if receipt and receipt.product_code not in _STANDALONE_DB:
                    item.instance_id = None
            elif item.outcome != "failed":
                item.outcome = "unverified"
        return item

    def wait(
        self,
        order_id: int | CatalogReceipt,
        *,
        execution_id: int | None = None,
        timeout: float = 1800,
        poll_interval: float = 3,
    ) -> CatalogOrder:
        """Wait only for the workflow. An ORDERED receipt may still fail."""
        item_id = order_id.id if isinstance(order_id, CatalogReceipt) else order_id

        def read() -> CatalogOrder:
            nonlocal execution_id
            try:
                item = self.inspect(order_id, execution_id=execution_id)
            except NotFoundError:
                return CatalogOrder(id=item_id, outcome="pending")
            if item.execution_id:
                execution_id = item.execution_id
            if item.outcome in {"failed", "unverified"}:
                raise MTNCloudError(
                    f"Catalog workflow {item.id} {item.outcome}. "
                    + (item.price_policy_issue or "Check inventory for partial resources.")
                )
            return item

        return wait_for(
            read,
            lambda item: item.outcome == "complete",
            description=f"catalog execution for item {item_id}",
            timeout=timeout,
            interval=poll_interval,
        )

    def verify_vm(self, receipt: CatalogReceipt, *, execution_id: int) -> AppMember:
        """Confirm a standalone workflow's explicit VM link and the selected placement."""
        if receipt.product_code not in _STANDALONE_DB:
            raise ValueError("This product does not establish standalone VM membership.")
        item = self.inspect(receipt, execution_id=execution_id)
        if item.outcome != "complete" or not item.instance_id:
            raise MTNCloudError("The workflow did not confirm a unique standalone VM.")
        project_network(
            self._http, receipt.network_id, receipt.group_id, receipt.cloud_id, receipt.project_id
        )
        raw = self._http.get(f"/instances/{item.instance_id}", sensitive=True).get("instance")
        if not isinstance(raw, dict) or len(raw.get("containerDetails") or []) > 1:
            raise MTNCloudError("The workflow does not identify a single VM.")
        try:
            vm = Instance.model_validate(raw)
        except ValueError:
            raise MTNCloudError("Invalid catalog instance detail.") from None
        if (
            not _matches_vm(vm, item.instance_id, receipt)
            or _primary_network(vm) != receipt.network_id
        ):
            raise MTNCloudError("The linked VM does not match the order.")
        if self._issued.get(receipt.id) is receipt:
            if receipt._instance is not None and receipt._instance != vm.id:
                raise MTNCloudError("Original workflow VM changed.")
            if len(vm.containers or []) == 1:
                receipt._instance = vm.id
            elif receipt._instance is not None:
                raise MTNCloudError("Original standalone server count changed.")
        return AppMember(id=vm.id, name=vm.name, status=vm.status, network_id=receipt.network_id)

    def delete_vm(
        self,
        receipt: CatalogReceipt,
        *,
        execution_id: int,
        confirm_instance_id: int,
        recovery_protection: RecoveryPolicy | None = None,
        timeout: float = 600,
    ) -> bool:
        """Permanently remove a standalone VM verified on this client's original receipt."""
        if (
            self._issued.get(receipt.id) is not receipt
            or not _positive(execution_id)
            or receipt._execution != execution_id
            or not _positive(confirm_instance_id)
            or receipt._instance != confirm_instance_id
            or not math.isfinite(timeout)
            or timeout <= 0
        ):
            raise ValueError(
                "Use the original verified receipt, execution and VM ID, and positive timeout."
            )
        current = self.verify_vm(receipt, execution_id=execution_id)
        if current.id != confirm_instance_id:
            raise MTNCloudError("The workflow VM no longer matches the confirmed target.")
        return _CatalogInstances(self._http).delete(
            confirm_instance_id,
            wait=True,
            timeout=timeout,
            recovery_protection=recovery_protection,
        )

    def _verify_database_product(self, item: CatalogOrder, code: str) -> None:
        products = list(CatalogResource(self._http).iter_all())
        if any(p.code for p in products):
            expected = _unique(p for p in products if p.code == code)
        else:
            aliases = {name.casefold() for name in _CUSTOMER_NAMES[code]}
            expected = _unique(p for p in products if p.name.casefold() in aliases)
        if not item.type or item.type.id != expected.id or item.type.code not in (None, "", code):
            raise MTNCloudError("Database product does not match the requested order.")

    def database_service(
        self,
        receipt: CatalogReceipt | int,
        *,
        execution_id: int,
        app_id: int | None = None,
        expected_ids: Sequence[int] | None = None,
        include_snapshots: bool = False,
        product: str | None = None,
        name: str | None = None,
        network_id: int | None = None,
        node_count: int | None = None,
    ) -> DatabaseService:
        """Observe a database or cache via a receipt or independently verified order inputs."""
        original = receipt if isinstance(receipt, CatalogReceipt) else None
        if original:
            if any(x is not None for x in (product, name, network_id, node_count)):
                raise ValueError(
                    "Use the recorded product, name, network and node count on a receipt."
                )
            code, name = original.product_code, original.name
            network_id, node_count = original.network_id, original.nodes
            if self._issued.get(original.id) is original:
                if original._app is not None:
                    if app_id not in (None, original._app):
                        raise MTNCloudError("Original database application changed.")
                    app_id = original._app
                if expected_ids is None:
                    expected_ids = original.initial_instance_ids
        else:
            code = _DATABASE_CODES.get(product or "", "")
        if not name or not name.strip() or not _positive(network_id) or code not in _CUSTOMER_NAMES:
            raise ValueError(
                "A supported database or cache, service name and network are required."
            )
        if not _positive(execution_id) or (app_id is not None and not _positive(app_id)):
            raise ValueError("Expected positive execution and application IDs.")
        managed = code == "MDBS001"
        if (
            managed
            and not _positive(node_count)
            or not managed
            and (node_count is not None or app_id is not None)
        ):
            raise ValueError(
                "Provide node_count for managed databases only. Only they have an app_id."
            )
        if expected_ids is not None and (
            not all(map(_positive, expected_ids))
            or len(set(expected_ids)) != (node_count or 1)
            or len(expected_ids) != len(set(expected_ids))
        ):
            raise ValueError("Supply one distinct positive instance ID per expected database node.")

        item = self.inspect(receipt, execution_id=execution_id)
        if not original:
            self._verify_database_product(item, code)
        service = DatabaseService(
            order_id=item.id,
            execution_id=execution_id,
            nodes=[],
            provisioning_status=item.provisioning_status,
        )
        if item.outcome != "complete":
            return service
        if managed:
            if not item.app_id or app_id not in (None, item.app_id):
                raise MTNCloudError("Missing or changed application link.")
            service.app_id = item.app_id
            try:
                app = AppsResource(self._http)._observe(
                    item.app_id, execution_id, expected_ids, network_id
                )
            except NotFoundError:
                service.provisioning_status = "pending"
                return service
            if app.name != name:
                raise MTNCloudError("The original application name changed.")
            if app.delivery != "running":
                service.provisioning_status = app.delivery
                return service
            if len(app.members) != node_count:
                service.provisioning_status = (
                    "pending" if len(app.members) < (node_count or 1) else "drifted"
                )
                return service
            members = app.members
        else:
            if not item.instance_id:
                return service
            if expected_ids is not None and item.instance_id not in expected_ids:
                service.provisioning_status = "drifted"
                return service
            members = [AppMember(id=item.instance_id)]

        network = (
            project_network(
                self._http, network_id, original.group_id, original.cloud_id, original.project_id
            )
            if original
            else NetworksResource(self._http).get(network_id)
        )
        nodes = self._database_nodes(
            service, members, network, None if managed else name, include_snapshots
        )
        if nodes:
            service.provisioning_status = "running"
            service.nodes = nodes
            if original and self._issued.get(original.id) is original:
                current = tuple(node.instance_id for node in nodes)
                if original._members is not None and original._members != current:
                    service.provisioning_status = "drifted"
                    service.nodes = []
                    return service
                original._app = service.app_id
                original._members = current
        return service

    def _database_nodes(
        self,
        service: DatabaseService,
        members: list[AppMember],
        network: Network,
        standalone_name: str | None,
        include_snapshots: bool,
    ) -> list[DatabaseNode]:
        """A partial read must never expose a subset of the expected addresses."""
        if not network.cloud_id or not network.zone_pool or not network.zone_pool.id:
            raise MTNCloudError("Cannot verify database network placement.")
        subnet = IPv4Network(network.cidr or "", strict=False)
        nodes: list[DatabaseNode] = []
        for member in members:
            try:
                data = self._http.get(f"/instances/{member.id}", sensitive=True).get("instance")
            except NotFoundError:
                service.provisioning_status = "pending"
                return []
            if not isinstance(data, dict):
                raise MTNCloudError("Missing database instance detail.")
            try:
                vm = Instance.model_validate(data)
            except ValueError:
                raise MTNCloudError("Invalid database instance detail.") from None
            details = data.get("containerDetails") or []
            server = (details[0].get("server") or {}) if len(details) == 1 else {}
            cards = server.get("interfaces") or []
            if vm.id != member.id or (
                standalone_name and (vm.name or "").casefold() != standalone_name.casefold()
            ):
                raise MTNCloudError("Database VM identity changed.")
            if not vm.is_running:
                service.provisioning_status = (
                    "failed" if vm.status.lower() in _FAILED else "pending"
                )
                return []
            if not (
                vm.cloud_id == network.cloud_id
                and vm.project_id == network.zone_pool.id
                and (not network.group or vm.group_id in (None, network.group.id))
                and len(data.get("containers") or []) == 1
                and len(cards) == 1
                and (cards[0].get("network") or {}).get("id") == network.id
                and len(vm.interfaces) <= 1
                and (not vm.interfaces or _primary_network(vm) == network.id)
                and vm.ip_address
                and vm.ip_address == server.get("internalIp")
            ):
                raise MTNCloudError(f"Cannot verify a single database server for VM {member.id}.")
            ip = IPv4Address(vm.ip_address)
            if (
                not any(ip in prefix for prefix in _PRIVATE_RANGES)
                or ip not in subnet
                or any(node.address == str(ip) for node in nodes)
            ):
                raise MTNCloudError(
                    "Cannot verify a unique private address on the requested network."
                )
            points = None
            if include_snapshots:
                snapshots = _MemberSnapshots(self._http)
                snapshots._path = f"/instances/{vm.id}/snapshots"
                points = sum(
                    (row.status or "").lower() in {"complete", "available"}
                    for row in snapshots.iter_all()
                )
            nodes.append(
                DatabaseNode(
                    instance_id=vm.id,
                    plan_id=vm.plan.id if vm.plan else None,
                    tier=member.tier,
                    address=str(ip),
                    recovery_points=points,
                )
            )
        return nodes


_PRIVATE_RANGES = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


class _MemberSnapshots(BaseResource[Snapshot]):
    _model = Snapshot
    _name = "database snapshot"
    _list_key = "snapshots"
    _sensitive = True


def _matches_vm(vm: Instance, member_id: int, receipt: CatalogReceipt) -> bool:
    return (
        vm.id == member_id
        and vm.is_running
        and vm.project_id == receipt.project_id
        and vm.cloud_id == receipt.cloud_id
        and vm.group_id in {None, receipt.group_id}
        and (receipt.product_code == "MDBS001" or vm.name == receipt.name)
    )


def _primary_network(vm: Instance) -> int | None:
    try:
        return network_ids(vm)[0]
    except ValidationError:
        return None


def _membership(data: dict[str, Any]) -> dict[int, str | None]:
    """Cross-check flat and tiered views when both are present."""
    tiers, flat = data.get("appTiers"), data.get("instances")
    if tiers is None and flat is None:
        raise MTNCloudError("Application membership unavailable.")
    members: dict[int, str | None] = {}
    for tier in tiers or []:
        if not isinstance(tier.get("appInstances"), list):
            raise MTNCloudError("Application tier membership unavailable.")
        for ref in tier["appInstances"]:
            instance_id = (ref.get("instance") or {}).get("id")
            if not _positive(instance_id) or instance_id in members:
                raise MTNCloudError("Invalid or repeated application tier member.")
            members[instance_id] = (tier.get("tier") or {}).get("name")
    if flat is not None:
        ids = [row.get("id") for row in flat]
        if not all(map(_positive, ids)) or len(set(ids)) != len(ids):
            raise MTNCloudError("Invalid or repeated application instance.")
        if tiers is None:
            return dict.fromkeys(ids)
        if members.keys() != set(ids):
            raise MTNCloudError("Application inventory disagrees with tier membership.")
    return members


class AppsResource(BaseResource[App]):
    """Read application summaries and reconcile their observed VM membership."""

    _sensitive = True
    _path = "/apps"
    _model = App
    _name = "application"
    _list_key = "apps"
    _item_key = "app"

    def search(self, *, name_regex: str | None = None) -> list[App]:
        """Return matching applications across every page in ID order."""
        return sorted(self.iter_all(name_regex=name_regex), key=lambda item: item.id)

    def _detail(self, app_id: int) -> dict[str, Any]:
        if not _positive(app_id):
            raise ValueError("A positive application ID is required.")
        data = self._http.get(f"/apps/{app_id}", sensitive=True).get("app")
        if not isinstance(data, dict) or data.get("id") != app_id:
            raise MTNCloudError("Application response returned a different ID.")
        return data

    def get(self, app_id: int) -> App:
        return App.model_validate(self._detail(app_id))

    def observe(
        self,
        app_id: int | None = None,
        *,
        order_id: int | CatalogReceipt | None = None,
        execution_id: int | None = None,
        expected_ids: Sequence[int] | None = None,
        network_id: int | None = None,
    ) -> AppObservation:
        """Inspect an application by ID or verify its structured catalog link."""
        if order_id is not None:
            order = CatalogOrderResource(self._http).inspect(order_id, execution_id=execution_id)
            if (
                order.outcome != "complete"
                or not order.app_id
                or app_id not in (None, order.app_id)
            ):
                raise MTNCloudError("The catalog execution did not confirm this application.")
            app_id, execution_id = order.app_id, order.execution_id
        elif execution_id is not None or app_id is None:
            raise ValueError("Supply an application ID or a catalog order with execution ID.")
        return self._observe(app_id, execution_id, expected_ids, network_id)

    def _observe(
        self,
        app_id: int,
        execution_id: int | None,
        expected_ids: Sequence[int] | None,
        network_id: int | None,
    ) -> AppObservation:
        if expected_ids is not None and not all(map(_positive, expected_ids)):
            raise ValueError("Expected application member IDs must be positive.")
        if network_id is not None and not _positive(network_id):
            raise ValueError("Expected a positive network ID.")
        data = self._detail(app_id)
        membership = _membership(data)
        expected = set(expected_ids) if expected_ids is not None else None
        added = sorted(membership.keys() - expected) if expected is not None else None
        missing = sorted(expected - membership.keys()) if expected is not None else None
        members = []
        status = (data.get("status") or "").lower()
        failed, pending = status in _FAILED, status != "running" or not membership
        unverified = False
        networks = {}
        for instance_id, tier in sorted(membership.items()):
            member = AppMember(id=instance_id, tier=tier)
            members.append(member)
            try:
                vm = _CatalogInstances(self._http).get(instance_id)
            except NotFoundError:
                pending = True
                continue
            if vm.id != instance_id:
                raise MTNCloudError("Application member returned a different ID.")
            member.name, member.status, member.network_id = vm.name, vm.status, _primary_network(vm)
            failed = failed or vm.status.lower() in _FAILED
            pending = pending or not vm.is_running
            if not member.network_id or network_id not in (None, member.network_id):
                unverified = True
                continue
            if member.network_id not in networks:
                networks[member.network_id] = NetworksResource(self._http).get(member.network_id)
            network = networks[member.network_id]
            if (
                not network.zone_pool
                or network.zone_pool.id != vm.project_id
                or not vm.cloud_id
                or vm.cloud_id != network.cloud_id
            ):
                unverified = True
        return AppObservation(
            id=app_id,
            name=data.get("name"),
            status=data.get("status"),
            execution_id=execution_id,
            members=members,
            added=added,
            missing=missing,
            delivery=(
                "failed"
                if failed
                else "drifted"
                if added or missing
                else "unverified"
                if unverified
                else "pending"
                if pending
                else "running"
            ),
        )
