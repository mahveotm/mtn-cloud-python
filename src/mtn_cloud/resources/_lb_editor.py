"""Protocol for the network editor. A task receipt alone cannot confirm a change."""

from __future__ import annotations

import json
import secrets
import threading
from collections.abc import Sequence
from typing import Any, TypeVar

from pydantic import ValidationError

from mtn_cloud.exceptions import MTNCloudError, NotFoundError
from mtn_cloud.http import HTTPClient
from mtn_cloud.models.load_balancer import (
    LoadBalancer,
    LoadBalancerCondition,
    LoadBalancerListener,
    LoadBalancerMember,
    LoadBalancerPolicy,
    LoadBalancerPool,
    _Component,
)
from mtn_cloud.resources._managed import fields, positive_id
from mtn_cloud.resources._network_jobs import task_output
from mtn_cloud.resources.automation import TasksResource
from mtn_cloud.resources.base import wait_for

T = TypeVar("T", bound=_Component)


def select(rows: Sequence[T] | None, object_id: str) -> T | None:
    if rows is None or len({row.id for row in rows}) != len(rows):
        raise MTNCloudError("Load balancer collection is missing or has ambiguous identities.")
    return next((row for row in rows if row.id == object_id), None)


def policies(lb: LoadBalancer, listener_id: str) -> list[LoadBalancerPolicy]:
    listener = select(lb.listeners, listener_id)
    if (
        listener is None
        or listener.protocol not in ("HTTP", "TERMINATED_HTTPS")
        or listener.policy_error
        or listener.policies is None
    ):
        raise MTNCloudError("Cannot verify HTTP listener policies.")
    rows = listener.policies
    if {row.position for row in rows} != set(range(1, len(rows) + 1)):
        raise MTNCloudError("Cannot verify policy order.")
    return rows


def component(
    lb: LoadBalancer, kind: str, object_id: str, pool_id: str, listener_id: str
) -> _Component | None:
    if kind == "loadbalancer":
        return lb
    if kind == "listener":
        return select(lb.listeners, object_id)
    if kind == "l7policy":
        return select(policies(lb, listener_id), object_id)
    if kind == "pool":
        return select(lb.pools, object_id)
    pool = select(lb.pools, pool_id)
    if pool is None:
        raise MTNCloudError("The selected pool no longer exists.")
    if kind == "member":
        return select(pool.members, object_id)
    if kind == "monitor" and pool.monitor_known:
        monitor = pool.health_monitor
        return monitor if monitor and monitor.id == object_id else None
    raise MTNCloudError("Cannot verify health monitor identity.")


def _deletable(lb: LoadBalancer, current: _Component, listener_id: str) -> None:
    if isinstance(current, LoadBalancer):
        if current.pools != [] or current.listeners != []:
            raise ValueError("Verify and remove all pools and listeners first.")
    elif isinstance(current, LoadBalancerPool):
        if current.members != [] or not current.monitor_known or current.health_monitor:
            raise ValueError("Verify and remove pool members and the health monitor first.")
    elif isinstance(current, LoadBalancerListener):
        if current.protocol in ("HTTP", "TERMINATED_HTTPS") and (
            current.policies != [] or current.policy_error
        ):
            raise ValueError("Verify and remove all listener policies first.")
    elif isinstance(current, LoadBalancerPolicy):
        if (
            current.position != len(policies(lb, listener_id))
            or current.rules_error
            or not current.rules
        ):
            raise ValueError("Verify the policy and remove higher positions first.")
    elif isinstance(current, LoadBalancerMember):
        if any(t.startswith("morpheus:group:") for t in current.tags or []):
            raise ValueError("Remove grouped members by target.")


_NAMES = {
    "adminStateUp": "enabled",
    "defaultPoolId": "default_pool_id",
    "defaultTlsContainerRef": "tls_certificate_ref",
    "vipSubnetId": "vip_subnet_id",
    "maxRetries": "max_retries",
    "redirectPoolId": "redirect_pool_id",
    "redirectUrl": "redirect_url",
}


def _matches(current: _Component, settings: dict[str, Any]) -> bool:
    if isinstance(current, LoadBalancer) and not current.vip_address:
        return False
    if isinstance(current, LoadBalancerPolicy):
        if current.rules_error or not current.rules:
            return False
        if (current.redirect_url or "") != settings.get("redirectUrl", "") or (
            current.redirect_pool_id or ""
        ) != settings.get("redirectPoolId", ""):
            return False
        expected = [
            LoadBalancerCondition(
                type=row["type"], value=row["value"], compare_type=row["compareType"], enabled=True
            )
            for row in settings["rules"]
        ]
        if len(expected) != len(current.rules) or any(row not in current.rules for row in expected):
            return False
    return all(
        getattr(current, _NAMES.get(key, key)) == value
        for key, value in settings.items()
        if key not in {"listeners", "pools", "tags", "rules"}
    )


def _created_id(reply: dict[str, Any], kind: str, request_id: str, listener_id: str) -> str:
    result = reply.get("result") or {}
    lb = result.get("loadbalancer") or result.get("loadBalancer") or {}
    source = lb if kind == "loadbalancer" else reply.get("piece") or {}
    if source.get("id"):
        return str(source["id"])
    step_kind = "health monitor" if kind == "monitor" else kind
    ids = [
        s["id"]
        for s in result.get("steps") or []
        if s.get("kind") == step_kind and (s.get("applied") or s.get("created")) and s.get("id")
    ]
    if len(ids) == 1:
        return str(ids[0])
    if kind == "l7policy" and lb:
        tagged = [
            row
            for row in policies(LoadBalancer.model_validate(lb), listener_id)
            if f"mtncloud-req-{request_id}" in (row.tags or [])
        ]
        if len(tagged) == 1:
            return tagged[0].id
    raise MTNCloudError(f"No confirmed object ID. Inspect request {request_id} before retrying.")


class LoadBalancerEditor:
    """Only one write at a time per client, through the final readback."""

    def __init__(self, http: HTTPClient) -> None:
        self.http = http
        self.lock = threading.Lock()
        self._task_id: int | None = None

    def _task(self) -> int:
        if self._task_id is None:
            tasks = [
                t.id
                for t in TasksResource(self.http).iter_all()
                if t.code == "lboperate.terraform"
                and t.visibility == "public"
                and t.task_type
                and t.task_type.code == "octaviaLbOperations"
            ]
            if len(tasks) != 1:
                raise MTNCloudError("Expected one accessible public lboperate.terraform task.")
            self._task_id = positive_id(tasks[0])
        return self._task_id

    def run(self, action: str, network_id: int, **options: Any) -> dict[str, Any]:
        """Never replay a write. Do not expose failed plugin output."""
        job = {
            "name": f"sdk-lb-{action}-{secrets.token_hex(4)}",
            "targetType": "appliance",
            "customOptions": {
                "networkId": str(positive_id(network_id)),
                "action": action,
                **options,
            },
        }
        receipt = self.http.post(
            f"/tasks/{self._task()}/execute", json={"job": job}, sensitive=True
        )
        job_id = (receipt.get("jobExecution") or {}).get("id")
        output = task_output(self.http, job_id or 0)
        try:
            reply = json.loads(output)
        except ValueError:
            raise MTNCloudError(f"Invalid load balancer answer in job {job_id}.") from None
        if not isinstance(reply, dict):
            raise MTNCloudError(f"Unexpected load balancer response for job {job_id}.")
        if reply.get("success") is not True or reply.get("action") != action:
            reason = str(reply.get("error") or "").lower()
            if action == "read" and any(
                text in reason for text in ("not found", "could not be found", "404")
            ):
                if options["lbId"] not in self.inventory(network_id):
                    raise NotFoundError(resource_type="LoadBalancer", resource_id=options["lbId"])
            raise MTNCloudError(f"Inspect load balancer job {job_id} before retrying {action}.")
        return reply

    def inventory(self, network_id: int) -> dict[str, dict[str, Any]]:
        result = self.run("list", network_id).get("result") or {}
        rows = result.get("loadbalancers", result.get("loadBalancers"))
        if (
            result.get("canManage") is not True
            or not isinstance(rows, list)
            or result.get("total") != len(rows)
        ):
            raise MTNCloudError("Incomplete load balancer inventory.")
        inventory: dict[str, dict[str, Any]] = {}
        for row in rows:
            if not isinstance(row, dict) or not row.get("id") or row["id"] in inventory:
                raise MTNCloudError("Invalid load balancer identity.")
            inventory[row["id"]] = row
        return inventory

    def read(self, network_id: int, lb_id: str) -> LoadBalancer:
        if not lb_id:
            raise ValueError("Specify the load balancer ID.")
        result = self.run("read", network_id, lbId=lb_id).get("result") or {}
        try:
            lb = LoadBalancer.model_validate(
                result.get("loadbalancer") or result.get("loadBalancer")
            )
        except ValidationError:
            raise MTNCloudError(f"Incomplete response for load balancer {lb_id}.") from None
        if lb.id != lb_id or not lb.provisioning_status:
            raise MTNCloudError("Load balancer identity or provisioning status is unconfirmed.")
        return lb

    def active(self, network_id: int, lb_id: str) -> LoadBalancer:
        lb = self.read(network_id, lb_id)
        if lb.provisioning_status != "ACTIVE":
            raise MTNCloudError(f"Load balancer {lb_id} is {lb.provisioning_status}.")
        return lb

    def save(
        self,
        model: type[T],
        kind: str,
        network_id: int,
        lb_id: str,
        spec: dict[str, Any],
        *,
        pool_id: str = "",
        listener_id: str = "",
        object_id: str | None = None,
    ) -> T:
        """Submit one create or update. For updates carry forward omitted mutable fields."""
        if object_id == "" or (kind != "loadbalancer" and not lb_id):
            raise ValueError("A nonempty object ID is required.")
        if "name" in spec and not spec["name"].strip():
            raise ValueError("Specify a nonempty name.")
        with self.lock:
            create = object_id is None
            action = f"{kind}-create" if create else f"{kind}-update"
            options = fields(
                lbId=lb_id or None, poolId=pool_id or None, listenerId=listener_id or None
            )
            if create:
                if kind == "loadbalancer":
                    action = "create"
                if kind == "member":
                    action = "member-add"
                options["requestId"] = secrets.token_hex(16)
            elif kind not in ("loadbalancer", "monitor"):
                options[f"{kind}Id"] = object_id
            expected = spec.copy()
            if lb_id:
                lb = self.active(network_id, lb_id)
                if object_id:
                    old = component(lb, kind, object_id, pool_id, listener_id)
                    if old is None or old.provisioning_status != "ACTIVE":
                        raise MTNCloudError("The selected component is missing or inactive.")
                    for key in _MUTABLE[kind]:
                        if key not in spec:
                            spec[key] = getattr(old, _NAMES.get(key, key))
                        if spec[key] is None:
                            raise MTNCloudError(f"Cannot verify {kind} {key} before update.")
                    for key in _FIXED[kind]:
                        expected[key] = getattr(old, key)
                        if expected[key] is None:
                            raise MTNCloudError(f"Missing {kind} {key} in MTN response.")
                    if (
                        isinstance(old, LoadBalancerListener)
                        and "defaultTlsContainerRef" not in spec
                        and old.tls_certificate_ref
                    ):
                        spec["defaultTlsContainerRef"] = old.tls_certificate_ref
                    expected.update(spec)
                _verify_parents(lb, kind, expected, pool_id, listener_id, create)
            try:
                reply = self.run(action, network_id, spec=spec, **options)
                if object_id is None:
                    object_id = _created_id(reply, kind, options["requestId"], listener_id)
                lb_id = lb_id or object_id
                result = self._confirm(
                    network_id, lb_id, kind, object_id, pool_id, listener_id, expected
                )
                if not isinstance(result, model):
                    raise MTNCloudError("Unexpected load balancer component.")
                return result
            except MTNCloudError as error:
                error.response = fields(
                    network_id=network_id, request_id=options.get("requestId"), object_id=object_id
                )
                raise

    def remove(
        self,
        kind: str,
        network_id: int,
        lb_id: str,
        object_id: str,
        *,
        pool_id: str = "",
        listener_id: str = "",
    ) -> bool:
        if not object_id:
            raise ValueError("Specify the object ID.")
        with self.lock:
            lb = self.active(network_id, lb_id)
            current = component(lb, kind, object_id, pool_id, listener_id)
            if current is None:
                return True
            if current.provisioning_status != "ACTIVE":
                raise MTNCloudError("The selected component is inactive.")
            _deletable(lb, current, listener_id)
            options = fields(lbId=lb_id, poolId=pool_id or None, listenerId=listener_id or None)
            if kind not in ("loadbalancer", "monitor"):
                options[f"{kind}Id"] = object_id
            action = {"loadbalancer": "delete", "member": "member-remove"}.get(
                kind, f"{kind}-delete"
            )
            self.run(action, network_id, **options)
            self._confirm(network_id, lb_id, kind, object_id, pool_id, listener_id, None)
            return True

    def _confirm(
        self,
        network_id: int,
        lb_id: str,
        kind: str,
        object_id: str,
        pool_id: str,
        listener_id: str,
        expected: dict[str, Any] | None,
    ) -> _Component | None:
        def read() -> LoadBalancer | None:
            if kind == "loadbalancer" and expected is None:
                return (
                    None
                    if lb_id not in self.inventory(network_id)
                    else self.read(network_id, lb_id)
                )
            return self.read(network_id, lb_id)

        def ready(lb: LoadBalancer | None) -> bool:
            if lb is None:
                return expected is None
            if lb.provisioning_status == "ERROR":
                raise MTNCloudError(f"Load balancer {lb.id} entered ERROR.")
            if lb.provisioning_status != "ACTIVE":
                return False
            obj = component(lb, kind, object_id, pool_id, listener_id)
            if expected is None:
                return obj is None
            if obj and obj.provisioning_status == "ERROR":
                raise MTNCloudError(f"{kind} {obj.id} entered ERROR.")
            return bool(obj and obj.provisioning_status == "ACTIVE" and _matches(obj, expected))

        snapshot = wait_for(read, ready, description=f"{kind} {object_id}", timeout=720, interval=4)
        return component(snapshot, kind, object_id, pool_id, listener_id) if snapshot else None


_MUTABLE = {
    "loadbalancer": ("name",),
    "listener": ("name", "adminStateUp", "defaultPoolId"),
    "member": ("name", "adminStateUp", "weight"),
    "pool": ("name", "adminStateUp", "algorithm"),
    "monitor": ("name", "adminStateUp", "delay", "timeout", "maxRetries"),
}
_FIXED = {
    "loadbalancer": (),
    "listener": ("protocol", "port"),
    "member": ("address", "port"),
    "pool": ("protocol",),
    "monitor": ("type",),
}


def _verify_parents(
    lb: LoadBalancer,
    kind: str,
    spec: dict[str, Any],
    pool_id: str,
    listener_id: str,
    create: bool,
) -> None:
    if kind in {"member", "monitor"}:
        pool = select(lb.pools, pool_id)
        if not pool:
            raise ValueError("Select a pool on this load balancer.")
        if kind == "monitor":
            if not 0 < spec["timeout"] < spec["delay"] or not 1 <= spec["maxRetries"] <= 10:
                raise ValueError("Use 0 < timeout < delay and 1 to 10 retries.")
            if create and (pool.health_monitor or not pool.monitor_known):
                raise ValueError("Cannot confirm the pool has no health monitor.")
            if spec["type"] == "UDP-CONNECT" and pool.protocol != "UDP":
                raise ValueError("UDP-CONNECT requires a UDP pool.")
    if kind == "listener":
        terminated = spec["protocol"] == "TERMINATED_HTTPS"
        if terminated != bool(spec.get("defaultTlsContainerRef")):
            raise ValueError("Provide a TLS container reference only for TERMINATED_HTTPS.")
        pool = select(lb.pools, spec["defaultPoolId"])
        if not pool or pool.protocol != ("HTTP" if terminated else spec["protocol"]):
            raise ValueError("Select a pool with a compatible protocol on this load balancer.")
    if kind == "l7policy":
        if spec["position"] != len(policies(lb, listener_id)) + 1:
            raise ValueError("Append a policy at the next available position.")
        if spec.get("redirectPoolId"):
            pool = select(lb.pools, spec["redirectPoolId"])
            if not pool or pool.protocol != "HTTP":
                raise ValueError("Redirect to an HTTP pool on this load balancer.")
