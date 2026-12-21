"""Safe catalog inventory, typed order inputs and resumable references."""

from __future__ import annotations

import os
import re
from ipaddress import IPv4Network
from typing import Annotated, Any, ClassVar, Literal, TypeVar

from pydantic import ConfigDict, Field, PrivateAttr, SecretStr, field_validator, model_validator

from mtn_cloud.models.base import BaseModel, Resource

_Positive = Annotated[int, Field(gt=0, strict=True)]
_Count = Annotated[int, Field(ge=0, strict=True)]
_Name = Annotated[str, Field(min_length=1)]
_Selector = _Name | _Positive


class CatalogProduct(Resource):
    model_config = ConfigDict(hide_input_in_errors=True)

    code: str | None = None


class CatalogItem(CatalogProduct):
    """Visible workflow metadata. The customer catalog can omit product codes."""

    name: _Name
    type: str | None = None
    context: str | None = None
    description: str | None = None
    form_type: str | None = Field(None, alias="formType")
    enabled: bool | None = None
    featured: bool | None = None
    allow_quantity: bool | None = Field(None, alias="allowQuantity")


class CatalogField(BaseModel):
    """Public form schema, excluding default values and workflow configuration."""

    id: int | None = None
    name: str = Field(alias="fieldName")
    label: str | None = Field(None, alias="fieldLabel")
    type: str
    display_order: int | None = Field(None, alias="displayOrder")
    required: bool | None = None
    hidden: bool | None = Field(None, alias="isHidden")
    locked: bool | None = Field(None, alias="isLocked")
    no_blank: bool | None = Field(None, alias="noBlank")
    require_on: str | None = Field(None, alias="requireOnCode")
    visible_on: str | None = Field(None, alias="visibleOnCode")
    depends_on: str | None = Field(None, alias="dependsOnCode")
    verify_pattern: str | None = Field(None, alias="verifyPattern")
    minimum: int | None = Field(None, alias="minVal")
    maximum: int | None = Field(None, alias="maxVal")


class CatalogOption(BaseModel):
    name: str
    value: str


class CatalogExecution(BaseModel):
    id: int | None = None
    status: str | None = None


class CatalogOrder(Resource):
    """A catalog inventory item. Inspect the execution before relying on its outcome."""

    model_config = ConfigDict(hide_input_in_errors=True)

    status: str | None = None
    order_date: str | None = Field(None, alias="orderDate")
    quantity: int | None = None
    type: CatalogProduct | None = None
    execution: CatalogExecution | None = None
    outcome: Literal["pending", "complete", "failed", "unverified"] = "unverified"
    price_policy_issue: str | None = None
    instance_id: int | None = None
    app_id: int | None = None
    cluster_id: int | None = None

    @property
    def provisioning_status(self) -> Literal["failed", "pending", "unverified"]:
        """A successful workflow still needs product-specific delivery checks."""
        if self.outcome == "failed":
            return "failed"
        if self.outcome == "pending":
            return "pending"
        return "unverified"

    @property
    def execution_id(self) -> int | None:
        return self.execution.id if self.execution else None


class CatalogPreview(BaseModel):
    """A resolved, non-secret summary. A verified quote is currently unavailable."""

    model_config = ConfigDict(frozen=True)

    product_id: _Positive
    product_code: _Name
    name: _Name
    group_id: _Positive
    cloud_id: _Positive
    project_id: _Positive
    network_id: _Positive
    plan_id: _Positive
    version: str | None = None
    cni_provider: str | None = None
    engine: str | None = None
    cluster_layout: str | None = None
    allowed_cidrs: tuple[str, ...] = ()
    worker_security_group_ids: tuple[int, ...] = ()
    volumes_gib: tuple[int, ...]
    security_group_ids: tuple[int, ...]
    masters: int | None = None
    workers: int | None = None
    worker_plan_id: int | None = None
    worker_disk_gib: int | None = None
    nodes: int | None = None
    price_verified: Literal[False] = False


class CatalogReceipt(CatalogPreview):
    """Persist this reference to resume observation without repeating a purchase."""

    id: _Positive
    # Imported inventory can be observed, but never establishes removal authority.
    _execution: int | None = PrivateAttr(default=None)
    _instance: int | None = PrivateAttr(default=None)
    _app: int | None = PrivateAttr(default=None)
    _members: tuple[int, ...] | None = PrivateAttr(default=None)

    @property
    def creation_execution_id(self) -> int | None:
        """Execution pinned on submission follow-up or first Kubernetes observation."""
        return self._execution

    @property
    def creation_instance_id(self) -> int | None:
        """Original standalone instance pinned by verify_vm, if available."""
        return self._instance

    @property
    def initial_instance_ids(self) -> tuple[int, ...] | None:
        """Original database members pinned by database_service."""
        return self._members


class _ServiceOrder(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, frozen=True)

    name: _Name
    group: _Selector | None = None
    project: _Selector | None = None
    cloud_id: _Positive | None = None
    network_id: _Positive
    plan: _Selector
    root_volume_size: _Positive
    security_groups: tuple[_Selector, ...] = ()

    @field_validator("admin_password", "database_password", mode="before", check_fields=False)
    @classmethod
    def _preserve_password(cls, value: object) -> object:
        # Wrap before the shared model's text normalization can strip spaces.
        return SecretStr(value) if isinstance(value, str) else value


_Order = TypeVar("_Order", bound="_PasswordOrder")


class _PasswordOrder(_ServiceOrder):
    _password_products: ClassVar[tuple[str, ...]]
    _password_field: ClassVar[str] = "admin_password"

    @classmethod
    def from_env(cls: type[_Order], *, password_env: str | None = None, **fields: Any) -> _Order:
        """Use the selected product's creation password from the runner environment."""
        if cls._password_field in fields:
            raise ValueError("Pass a password directly or use from_env, never both")
        products = cls._password_products
        product = products[0] if len(products) == 1 else fields.get("engine")
        if product not in products:
            raise ValueError("Select a supported engine before loading a password")
        prefix = f"MTN_CLOUD_{product.upper()}_PASSWORD"
        key = prefix if password_env is None else password_env
        if not re.fullmatch(prefix + r"(_[A-Z0-9_]+)?", key):
            raise ValueError(f"Use {prefix} or an uppercase suffixed variant")
        value = os.environ.get(key)
        if not value or not value.strip():
            raise ValueError(f"Set {key} before building this order")
        return cls.model_validate({**fields, cls._password_field: SecretStr(value)})


class _DatabaseAccess(_PasswordOrder):
    version: _Name
    allowed_cidrs: tuple[IPv4Network, ...] = Field(min_length=1)
    data_volumes: tuple[_Positive, ...] = ()

    @field_validator("allowed_cidrs", mode="before")
    @classmethod
    def _explicit_prefixes(cls, value: object) -> object:
        if not isinstance(value, (tuple, list)) or any(
            not isinstance(item, IPv4Network) and (not isinstance(item, str) or "/" not in item)
            for item in value
        ):
            raise ValueError("Use explicit client IPv4 networks. Use /32 for one address.")
        return value

    @model_validator(mode="after")
    def _restrict_clients(self) -> _DatabaseAccess:
        if any(prefix.prefixlen == 0 for prefix in self.allowed_cidrs):
            raise ValueError("Use explicit IPv4 client networks with prefixes /1 to /32.")
        return self


class DatabaseOrder(_DatabaseAccess):
    """Standalone database VM with optional database and user creation."""

    _password_field = "database_password"
    _password_products = ("mysql", "postgresql", "mariadb")
    engine: Literal["mysql", "postgresql", "mariadb"]
    database_name: _Name | None = None
    database_user: _Name | None = None
    database_password: SecretStr | None = Field(None, exclude=True, repr=False)
    user_owns_database: bool = False
    require_ssl: bool = True
    use_host_ssl: bool = True
    auto_security_updates: bool = True
    password_expiry_days: _Count | None = None

    @model_validator(mode="after")
    def _check_user(self) -> DatabaseOrder:
        if (self.database_user is None) != (self.database_password is None):
            raise ValueError("Set database_user and database_password together.")
        if self.user_owns_database and not (self.database_name and self.database_user):
            raise ValueError("Ownership requires a database and a database user.")
        return self


class MongoDBOrder(_DatabaseAccess):
    _password_products = ("mongodb",)
    admin_username: _Name
    admin_password: SecretStr = Field(exclude=True, repr=False)


class _AdminOrder(_PasswordOrder):
    version: _Name
    admin_username: _Name
    admin_password: SecretStr = Field(exclude=True, repr=False)


class BoostCacheOrder(_AdminOrder):
    """Single-node Valkey service."""

    _password_products = ("boost_cache",)


class ManagedDatabaseOrder(_AdminOrder):
    _password_products = ("managed_database",)
    engine: Literal["mysql", "postgres"]
    nodes: Literal[1, 3]
    security_groups: tuple[_Selector, ...] = Field(min_length=1)
    data_volumes: tuple[_Positive, ...] = ()


class MessagingOrder(_AdminOrder):
    _password_products = ("kafka", "rabbitmq")
    engine: Literal["kafka", "rabbitmq"]

    @model_validator(mode="after")
    def _check_kafka(self) -> MessagingOrder:
        if self.engine == "kafka" and (not self.security_groups or self.root_volume_size < 100):
            raise ValueError(
                "Kafka requires a security group and at least 100 GiB of root storage."
            )
        return self


class _ClusterOrder(_ServiceOrder):
    security_groups: tuple[_Selector, ...] = Field(min_length=1)
    workers: _Count
    worker_plan: _Selector | None = None
    worker_disk: _Positive | None = None


class KubernetesOrder(_ClusterOrder):
    """Self-managed Kubernetes. MTN selects the Kubernetes version."""

    masters: Literal[1, 3]
    cni_provider: _Name
    virtual_ip: _Name | None = None
    data_volumes: tuple[_Positive, ...] = ()

    @model_validator(mode="after")
    def _check_topology(self) -> KubernetesOrder:
        if self.masters == 3 and not (self.workers and self.virtual_ip):
            raise ValueError("HA requires workers and a reserved virtual IP.")
        if self.masters == 1 and self.virtual_ip:
            raise ValueError("Only HA uses a virtual IP.")
        if self.workers == 0 and (self.worker_plan or self.worker_disk):
            raise ValueError("Omit worker settings for a single node.")
        return self


class ContainerEngineOrder(_ClusterOrder):
    """MTN Container Engine order, tracked by receipt only."""

    version: _Name
    cluster_layout: Literal["single", "ha3", "ha5"]
    workers: _Positive
    worker_security_groups: tuple[_Selector, ...] = ()
    pod_cidr: IPv4Network
    service_cidr: IPv4Network
    autoscaler_min_nodes: _Positive | None = None
    autoscaler_max_nodes: _Positive | None = None

    @model_validator(mode="after")
    def _check_networks_and_bounds(self) -> ContainerEngineOrder:
        if self.pod_cidr.overlaps(self.service_cidr):
            raise ValueError("Pod and service networks overlap.")
        lo, hi = self.autoscaler_min_nodes, self.autoscaler_max_nodes
        if (lo is None) != (hi is None) or (lo and hi and lo > hi):
            raise ValueError("Supply both autoscaler bounds with minimum <= maximum.")
        return self


ServiceOrder = (
    DatabaseOrder
    | MongoDBOrder
    | ManagedDatabaseOrder
    | BoostCacheOrder
    | MessagingOrder
    | KubernetesOrder
    | ContainerEngineOrder
)


class App(Resource):
    """An application summary. Membership can be available only on the detail endpoint."""

    model_config = ConfigDict(hide_input_in_errors=True)

    status: str | None = None
    instances: list[Resource] | None = None


class AppMember(Resource):
    tier: str | None = None
    status: str | None = None
    network_id: int | None = None


class AppObservation(Resource):
    execution_id: int | None = None
    status: str | None = None
    members: list[AppMember]
    added: list[int] | None
    missing: list[int] | None
    delivery: Literal["failed", "pending", "running", "drifted", "unverified"]


class DatabaseNode(BaseModel):
    instance_id: int
    tier: str | None = None
    address: str
    plan_id: int | None = None
    recovery_points: int | None = None


class DatabaseService(BaseModel):
    order_id: int
    execution_id: int
    app_id: int | None = None
    nodes: list[DatabaseNode]
    provisioning_status: Literal["failed", "pending", "running", "drifted", "unverified"]
