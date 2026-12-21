"""Tenant-scoped, read-only separation of duties and activity reviews."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any

from mtn_cloud.exceptions import ForbiddenError, MTNCloudError, NotFoundError
from mtn_cloud.http import HTTPClient
from mtn_cloud.models.audit import AccessReview, AccessReviewUser, ActivityEvent, PrivilegedActivity
from mtn_cloud.models.user import FeatureGrant
from mtn_cloud.resources._managed import positive_id, unique_ids

_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
_TIME = re.compile(
    r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?(Z|[+-]\d{2}:?[0-5]\d)", re.ASCII
)
_ACCESS = {"full", "full_decrypted", "read", "user", "none"}


def _digest(evidence: object) -> str:
    """Retain the provider's evidence field names, ordering and compact JSON encoding."""
    return hashlib.sha256(json.dumps(evidence, separators=(",", ":")).encode()).hexdigest()


def _id(value: Any) -> int | None:
    return value if type(value) is int and value > 0 else None


def _inventory(http: HTTPClient, collection: str) -> set[int]:
    """Audits require a stable total on every page, even when MTN caps the page size."""
    seen: set[int] = set()
    total = None
    while total is None or len(seen) < total:
        page = http.get(
            f"/{collection}",
            sensitive=True,
            params={"max": 500, "offset": len(seen), "sort": "id", "direction": "asc"},
        )
        meta, rows = page.get("meta"), page.get(collection)
        if not isinstance(meta, dict) or not isinstance(rows, list):
            raise MTNCloudError(f"Cannot verify the {collection} inventory.")
        count = meta.get("total")
        if (
            type(count) is not int
            or count < len(seen) + len(rows)
            or (total is not None and count != total)
            or type(meta.get("offset", 0)) is not int
            or meta.get("offset", len(seen)) != len(seen)
            or (not rows and count != len(seen))
        ):
            raise MTNCloudError(f"Inconsistent {collection} pagination.")
        total = count
        for row in rows:
            key = _id(row.get("id")) if isinstance(row, dict) else None
            if key is None or key in seen:
                raise MTNCloudError(f"Invalid or repeated {collection} ID.")
            seen.add(key)
    return seen


def _read_user(
    http: HTTPClient, tenant_id: int, user_id: int, permissions: bool, gaps: set[str]
) -> dict[str, Any] | None:
    path = f"/users/{user_id}"
    try:
        if permissions:
            try:
                detail = http.get(path, params={"includeAccess": "true"}, sensitive=True)
            except (ForbiddenError, NotFoundError):
                gaps.add(f"user:{user_id}:effective_permissions_unavailable")
                detail = http.get(path, sensitive=True)
        else:
            detail = http.get(path, sensitive=True)
    except (ForbiddenError, NotFoundError):
        gaps.add(f"user:{user_id}:detail_unavailable")
        return None
    user = detail.get("user")
    if (
        not isinstance(user, dict)
        or _id(user.get("id")) != user_id
        or _id(user.get("accountId")) != tenant_id
        or not isinstance(user.get("account"), dict)
        or _id(user["account"].get("id")) != tenant_id
    ):
        raise MTNCloudError(f"Cannot verify user {user_id} in the reviewed tenant.")
    return user


def _grants(
    user: dict[str, Any], requested: dict[str, set[str]], prefix: str, gaps: set[str]
) -> dict[str, str]:
    access = user.get("access")
    features = access.get("features") if isinstance(access, dict) else None
    if not features:
        gaps.add(prefix + "effective_permissions_unavailable")
        features = []
    if not isinstance(features, list):
        raise MTNCloudError("Invalid effective permissions.")
    observed: dict[str, str] = {}
    seen: set[str] = set()
    for grant in features:
        if not isinstance(grant, dict):
            raise MTNCloudError("Invalid effective permissions.")
        code, level = grant.get("code"), grant.get("access")
        if (
            not isinstance(code, str)
            or not _TOKEN.fullmatch(code)
            or code in seen
            or not isinstance(level, str)
            or not level
        ):
            raise MTNCloudError("Invalid or repeated effective grant.")
        seen.add(code)
        if requested and code not in requested:
            continue
        if level not in _ACCESS and level not in requested.get(code, set()):
            gaps.add(prefix + "unknown_access_level")
        elif code in requested:
            observed[code] = level
    for code in requested.keys() - observed.keys():
        gaps.add(prefix + "missing_feature:" + code)
    return dict(sorted(observed.items()))


def _review_user(
    user_id: int,
    user: dict[str, Any],
    roles: set[int],
    role_rules: dict[str, tuple[int, int]],
    feature_rules: dict[str, tuple[FeatureGrant, FeatureGrant]],
    requested: dict[str, set[str]],
    permissions: bool,
    gaps: set[str],
    conflicts: list[str],
) -> AccessReviewUser:
    prefix = f"user:{user_id}:"
    row = AccessReviewUser(user_id=user_id)
    if type(user.get("enabled")) is bool:
        row.enabled = user["enabled"]
    else:
        gaps.add(prefix + "enabled_unknown")
    assignments = user.get("roles")
    if assignments is None:
        gaps.add(prefix + "roles_unavailable")
    else:
        if not isinstance(assignments, list):
            raise MTNCloudError("Invalid role assignments.")
        assigned: set[int] = set()
        for role in assignments:
            role_id = _id(role.get("id") if isinstance(role, dict) else role)
            if role_id is None or role_id in assigned:
                raise MTNCloudError("Invalid or repeated role assignment.")
            assigned.add(role_id)
        row.role_ids = sorted(assigned)
        gaps.update(f"{prefix}role_not_visible:{rid}" for rid in assigned - roles)
        for rule, (a, b) in role_rules.items():
            if a in assigned and b in assigned:
                conflicts.append(prefix + rule)
    if permissions:
        grants = _grants(user, requested, prefix, gaps)
        row.feature_access = grants
        for rule, (first, second) in feature_rules.items():
            if grants.get(first.code) == first.access and grants.get(second.code) == second.access:
                conflicts.append(prefix + rule)
    return row


def _timestamp(value: datetime | str, *, event: bool = False) -> datetime:
    if isinstance(value, str):
        match = _TIME.fullmatch(value)
        if not match:
            raise ValueError("Expected an RFC 3339 timestamp with timezone.")
        date, fraction, offset = match.groups()
        if offset == "Z":
            offset = "+00:00"
        elif ":" not in offset:
            if not event:
                raise ValueError("Use a colon in RFC 3339 offsets.")
            offset = offset[:3] + ":" + offset[3:]
        if fraction:
            date += "." + fraction.ljust(6, "0")
        value = datetime.fromisoformat(date + offset)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Expected a timezone-aware timestamp.")
    return value.astimezone(timezone.utc)


def _utc(value: datetime) -> str:
    text = value.replace(tzinfo=None).isoformat()
    return (text.rstrip("0") if "." in text else text) + "Z"


def _event(
    raw: Any, start: datetime, end: datetime, seen: set[str], gaps: set[str]
) -> ActivityEvent | None:
    if not isinstance(raw, dict):
        gaps.add("invalid_event_id")
        return None
    try:
        ts = _timestamp(raw.get("ts", ""), event=True)
        if not start <= ts <= end:
            raise ValueError
    except (ValueError, OverflowError):
        gaps.add("invalid_or_outside_window")
        return None
    key = raw.get("_id")
    if not isinstance(key, str) or not _UUID.fullmatch(key):
        gaps.add("invalid_event_id")
        return None
    if key in seen:
        gaps.add("duplicate_event")
        return None
    seen.add(key)
    event = ActivityEvent(id=key, timestamp=ts)
    if type(raw.get("success")) is bool:
        event.success = raw["success"]
    else:
        gaps.add("missing_outcome")
    if isinstance(raw.get("user"), dict):
        event.actor_id = _id(raw["user"].get("id"))
    if event.actor_id is None:
        gaps.add("missing_actor")
    if raw.get("activityType") in ("Admin", "Alert", "Provisioning"):
        event.activity_type = raw["activityType"]
    else:
        gaps.add("unrecognized_activity_type")
    if raw.get("objectType") in ("ComputeServer", "Instance", "MonitorCheck", "User", "UserGroup"):
        event.object_type = raw["objectType"]
        event.object_id = _id(raw.get("objectId"))
    elif raw.get("objectType"):
        gaps.add("unrecognized_object_type")
    if event.object_id is None:
        gaps.add("missing_object")
    return event


def _activity(
    http: HTTPClient, start: datetime, end: datetime, gaps: set[str]
) -> list[ActivityEvent]:
    events: list[ActivityEvent] = []
    seen: set[str] = set()
    offset, total, remaining = 0, 0, False
    for page in range(20):
        result = http.get(
            "/activity",
            params={
                "start": _utc(start),
                "end": _utc(end),
                "sort": "ts",
                "order": "asc",
                "max": 500,
                "offset": offset,
            },
            sensitive=True,
        )
        items, meta = result.get("activity"), result.get("meta")
        if not isinstance(items, list):
            gaps.add("invalid_page")
            break
        for raw in items[: min(500, 1000 - offset)]:
            event = _event(raw, start, end, seen, gaps)
            if event is not None:
                if events and event.timestamp < events[-1].timestamp:
                    gaps.add("unstable_order")
                events.append(event)
        if (
            not isinstance(meta, dict)
            or any(type(meta.get(k)) is not int for k in ("offset", "size", "max", "total"))
            or meta["offset"] != offset
            or meta["size"] != len(items)
            or meta["max"] < 1
            or len(items) > min(meta["max"], 500)
            or meta["total"] < 0
        ):
            gaps.add("invalid_page")
            break
        # MTN can report the full count or the number left at this offset.
        if page == 0:
            total = meta["total"]
            if total >= 1000:
                gaps.add("event_limit")
        elif page == 1:
            remaining = meta["total"] == total - offset
        if (
            meta["total"] != (total - offset if remaining else total)
            or offset + len(items) > total
            or (not items and offset < total)
        ):
            gaps.add("inconsistent_total")
            break
        offset += len(items)
        if offset >= min(total, 1000):
            break
    else:
        gaps.add("page_limit")
    return sorted(events, key=lambda event: (event.timestamp, event.id))


class AuditsResource:
    """Review the caller-visible tenant inventory without changing it."""

    def __init__(self, http: HTTPClient) -> None:
        self._http = http

    def access(
        self,
        tenant_id: int,
        *,
        expected_user_ids: Iterable[int] | None = None,
        incompatible_role_pairs: Iterable[tuple[int, int]] = (),
        forbidden_feature_pairs: Iterable[tuple[FeatureGrant, FeatureGrant]] = (),
        require_effective_permissions: bool = False,
    ) -> AccessReview:
        """Review every visible user, including disabled accounts and users outside the roster."""
        expected = sorted(unique_ids(expected_user_ids)) if expected_user_ids is not None else None
        if expected == []:
            raise ValueError("Supply a nonempty independent roster or omit expected_user_ids.")
        role_rules: dict[str, tuple[int, int]] = {}
        for left, right in incompatible_role_pairs:
            a, b = sorted((positive_id(left), positive_id(right)))
            role_key = f"incompatible_roles:{a}:{b}"
            if a == b or role_key in role_rules:
                raise ValueError("Supply unique pairs of two distinct role IDs.")
            role_rules[role_key] = (a, b)
        feature_rules: dict[str, tuple[FeatureGrant, FeatureGrant]] = {}
        selected: dict[str, set[str]] = {}
        for first, second in forbidden_feature_pairs:
            for grant in (first, second):
                if not _TOKEN.fullmatch(grant.code) or not _TOKEN.fullmatch(grant.access):
                    raise ValueError("Invalid feature code or access level.")
                selected.setdefault(grant.code, set()).add(grant.access)
            key = "forbidden_features:" + ":".join(
                sorted([f"{first.code}={first.access}", f"{second.code}={second.access}"])
            )
            if first.code == second.code or key in feature_rules:
                raise ValueError("Supply unique pairs of two distinct feature codes.")
            feature_rules[key] = (first, second)
        permissions = require_effective_permissions or bool(feature_rules)
        self._http.verify_tenant(positive_id(tenant_id))
        user_ids = _inventory(self._http, "users")
        roles = _inventory(self._http, "roles")
        gaps: set[str] = set()
        if not user_ids or not roles:
            gaps.add("empty_inventory")
        gaps.update(f"user:{uid}:not_visible" for uid in set(expected or ()) - user_ids)
        for pair in role_rules.values():
            gaps.update(f"role:{rid}:not_visible" for rid in pair if rid not in roles)
        conflicts: list[str] = []
        users: list[AccessReviewUser] = []
        for user_id in sorted(user_ids):
            detail = _read_user(self._http, tenant_id, user_id, permissions, gaps)
            if detail is None:
                users.append(AccessReviewUser(user_id=user_id))
            else:
                users.append(
                    _review_user(
                        user_id,
                        detail,
                        roles,
                        role_rules,
                        feature_rules,
                        selected,
                        permissions,
                        gaps,
                        conflicts,
                    )
                )
        coverage = "expected_and_visible_users" if expected else "visible_users"
        conflicts.sort()
        evidence = {
            "Users": [
                {
                    "UserID": u.user_id,
                    "Enabled": u.enabled,
                    "RoleIDs": u.role_ids,
                    "FeatureAccess": u.feature_access,
                }
                for u in users
            ],
            "RoleIDs": sorted(roles),
            "Conflicts": conflicts,
            "Unresolved": sorted(gaps),
            "Coverage": coverage,
            "Complete": not gaps,
        }
        rules = sorted(role_rules.keys() | feature_rules.keys())
        return AccessReview(
            tenant_id=tenant_id,
            users=users,
            role_ids=sorted(roles),
            coverage=coverage,
            complete=not gaps,
            conflicts=conflicts,
            unresolved=sorted(gaps),
            evidence_sha256=_digest([tenant_id, rules, permissions, expected, evidence]),
        )

    def privileged_activity(
        self,
        tenant_id: int,
        *,
        start: datetime | str,
        end: datetime | str,
        approved_event_ids: Iterable[str] | None = None,
    ) -> PrivilegedActivity:
        """Read an inclusive window. Omitted approvals disable reconciliation, [] approves none."""
        start, end = _timestamp(start), _timestamp(end)
        if not start < end <= datetime.now(timezone.utc):
            raise ValueError("Expected start before end and end no later than now.")
        approved = set(approved_event_ids) if approved_event_ids is not None else None
        if approved is not None and any(
            not isinstance(k, str) or not _UUID.fullmatch(k) for k in approved
        ):
            raise ValueError("Approval IDs must be lowercase UUIDs.")
        self._http.verify_tenant(positive_id(tenant_id))
        gaps: set[str] = set()
        events = _activity(self._http, start, end, gaps)
        seen = {event.id for event in events}
        evidence = {
            "TenantID": tenant_id,
            "Start": _utc(start),
            "End": _utc(end),
            "Events": [
                {
                    "ID": e.id,
                    "Timestamp": _utc(e.timestamp),
                    "ActivityType": e.activity_type or "",
                    "ActorID": e.actor_id or 0,
                    "ObjectType": e.object_type or "",
                    "ObjectID": e.object_id or 0,
                    "Success": e.success,
                }
                for e in events
            ],
            "Unresolved": sorted(gaps),
        }
        return PrivilegedActivity(
            tenant_id=tenant_id,
            start=start,
            end=end,
            events=events,
            complete=not gaps,
            unresolved=sorted(gaps),
            evidence_sha256=_digest(evidence),
            unapproved_event_ids=sorted(seen - approved) if approved is not None else [],
            missing_event_ids=sorted(approved - seen) if approved is not None else [],
        )
