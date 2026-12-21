"""Kubernetes inventory, updates and verified server roles."""

from __future__ import annotations

from typing import Literal

from pydantic import AliasPath, ConfigDict, Field

from mtn_cloud.exceptions import MTNCloudError
from mtn_cloud.models.base import BaseModel, Resource


class KubernetesServer(BaseModel):
    id: int = Field(gt=0)
    role: str | None = Field(None, validation_alias=AliasPath("computeServerType", "nodeType"))


class AutoscalerGroup(Resource):
    min_nodes: int = Field(alias="minNodes")
    max_nodes: int = Field(alias="maxNodes")


class KubernetesCluster(Resource):
    model_config = ConfigDict(hide_input_in_errors=True)

    uuid: str | None = None
    status: str | None = None
    service_version: str | None = Field(None, alias="serviceVersion")
    type_code: str | None = Field(None, validation_alias=AliasPath("type", "code"))
    type_name: str | None = Field(None, validation_alias=AliasPath("type", "name"))
    group_id: int | None = Field(None, validation_alias=AliasPath("site", "id"))
    cloud_id: int | None = Field(None, validation_alias=AliasPath("zone", "id"))
    managed: bool | None = None
    autoscaler_enabled: bool | None = Field(None, alias="autoScalerEnabled")
    autoscaler_groups: list[AutoscalerGroup] | None = Field(None, alias="autoScalerGroups")
    servers: list[KubernetesServer] | None = None
    available_updates: dict[int, str] | None = None

    @property
    def node_roles(self) -> dict[int, str] | None:
        """Separate an unavailable server inventory from an empty one."""
        if self.servers is None:
            return None
        roles = {}
        for server in self.servers:
            if server.id in roles or not server.role:
                raise MTNCloudError("Missing role or duplicate Kubernetes server identity.")
            roles[server.id] = server.role
        return roles

    @property
    def is_kubernetes(self) -> bool:
        return self.type_code == "kubernetes-cluster" or (
            not self.type_code and self.type_name == "Kubernetes Cluster"
        )


class KubernetesUpdate(Resource):
    version: str = Field(alias="updateVersion")


class KubernetesDelivery(BaseModel):
    order_id: int
    execution_id: int
    cluster_id: int
    uuid: str
    roles: dict[int, str]
    initial_node_roles: dict[int, str] | None = None
    status: Literal["running", "drifted", "scaled"]
