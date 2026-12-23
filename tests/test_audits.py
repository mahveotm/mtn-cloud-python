"""Completeness and conflict reporting for caller-visible evidence."""

import pytest

from mtn_cloud.exceptions import ForbiddenError, MTNCloudError
from mtn_cloud.models.user import FeatureGrant
from mtn_cloud.resources.audits import AuditsResource


def test_role_conflicts_remain_visible_when_effective_permissions_are_denied(mock_http):
    mock_http.get.side_effect = [
        {"users": [{"id": 9}], "meta": {"total": 1}},
        {"roles": [{"id": 5}, {"id": 3}], "meta": {"total": 2}},
        ForbiddenError(),
        {
            "user": {
                "id": 9,
                "accountId": 41,
                "account": {"id": 41},
                "roles": [3, 5],
                "enabled": False,
            }
        },
    ]
    review = AuditsResource(mock_http).access(
        41,
        expected_user_ids=[10],
        incompatible_role_pairs=[(5, 3)],
        require_effective_permissions=True,
    )
    mock_http.verify_tenant.assert_called_once_with(41)
    assert not review.complete
    assert review.conflicts == ["user:9:incompatible_roles:3:5"]
    assert review.unresolved == ["user:10:not_visible", "user:9:effective_permissions_unavailable"]


def test_activity_reconciles_decreasing_totals_and_empty_approvals(mock_http):
    ids = [f"11111111-1111-1111-1111-{i:012d}" for i in range(3)]
    mock_http.get.side_effect = [
        {
            "activity": [
                {
                    "_id": event_id,
                    "ts": f"2025-01-01T00:00:0{i}+0000",
                    "activityType": "Admin",
                    "user": {"id": 9},
                    "objectType": "User",
                    "objectId": 5,
                    "success": False,
                }
            ],
            "meta": {"offset": i, "max": 1, "size": 1, "total": 3 - i},
        }
        for i, event_id in enumerate(ids)
    ]
    result = AuditsResource(mock_http).privileged_activity(
        41, start="2025-01-01T00:00:00Z", end="2025-01-01T00:00:02Z", approved_event_ids=[]
    )
    assert result.complete and result.unapproved_event_ids == ids


USERS = {"users": [{"id": 1}], "meta": {"total": 1}}
ROLES = {"roles": [{"id": 3}], "meta": {"total": 1}}
USER = {"id": 1, "accountId": 41, "account": {"id": 41}, "enabled": True, "roles": [3]}


def test_effective_feature_conflict_and_unrecognized_grants(sdk, mock_http):
    pair = (FeatureGrant(code="billing", access="full"), FeatureGrant(code="orders", access="full"))
    grants = [g.model_dump() for g in pair] + [{"code": "other", "access": "read"}]
    mock_http.get.side_effect = [
        USERS,
        ROLES,
        {"user": dict(USER, access={"features": grants})},
        USERS,
        ROLES,
        {"user": dict(USER, access={"features": [{"code": "billing", "access": "custom"}]})},
    ]
    result = sdk.audits.access(41, forbidden_feature_pairs=[pair])
    assert result.complete and result.conflicts == [
        "user:1:forbidden_features:billing=full:orders=full"
    ]
    assert result.users[0].feature_access == {"billing": "full", "orders": "full"}
    result = sdk.audits.access(41, forbidden_feature_pairs=[pair])
    assert not result.conflicts
    assert set(result.unresolved) == {
        "user:1:unknown_access_level",
        "user:1:missing_feature:orders",
        "user:1:missing_feature:billing",
    }


def test_unknown_access_is_distinct_from_empty_roles(sdk, mock_http):
    mock_http.get.side_effect = [
        {"users": [{"id": 1}, {"id": 2}], "meta": {"total": 2}},
        ROLES,
        {"user": dict(USER, roles=None, enabled=None)},
        ForbiddenError(),
        {"users": [], "meta": {"total": 0}},
        ROLES,
    ]
    result = sdk.audits.access(41, incompatible_role_pairs=[(3, 4)])
    assert set(result.unresolved) == {
        "role:4:not_visible",
        "user:1:enabled_unknown",
        "user:1:roles_unavailable",
        "user:2:detail_unavailable",
    }
    assert sdk.audits.access(41).unresolved == ["empty_inventory"]


def test_unreliable_access_inventory_stops_review(sdk, mock_http):
    mock_http.get.side_effect = [
        {},
        {"users": [], "meta": {"total": 1}},
        {"users": [{"id": 1}, {"id": 1}], "meta": {"total": 2}},
        USERS,
        ROLES,
        {"user": dict(USER, accountId=7)},
        USERS,
        ROLES,
        {"user": dict(USER, roles=[3, 3])},
    ]
    for message in ("inventory", "pagination", "repeated users", "tenant", "repeated role"):
        with pytest.raises(MTNCloudError, match=message):
            sdk.audits.access(41)


def test_invalid_review_rules_do_not_read_inventory(sdk, mock_http):
    grant = FeatureGrant(code="billing", access="full")
    with pytest.raises(ValueError, match="roster"):
        sdk.audits.access(41, expected_user_ids=[])
    with pytest.raises(ValueError, match="role IDs"):
        sdk.audits.access(41, incompatible_role_pairs=[(3, 4), (4, 3)])
    with pytest.raises(ValueError, match="feature codes"):
        sdk.audits.access(41, forbidden_feature_pairs=[(grant, grant)])
    mock_http.get.assert_not_called()


def test_activity_gaps_do_not_hide_valid_events(sdk, mock_http):
    start = "2025-01-01T00:00:00Z"
    end = "2025-01-01T00:00:02Z"
    first = "11111111-1111-1111-1111-111111111111"
    second = "22222222-2222-2222-2222-222222222222"
    bad = {"_id": first, "ts": "2025-01-01T00:00:01.1+00:00", "objectType": "unknown"}
    rows = [
        bad,
        bad,
        {"_id": second, "ts": start},
        None,
        {"ts": start},
        {"ts": "2024-01-01T00:00:00Z"},
    ]
    mock_http.get.return_value = {
        "activity": rows,
        "meta": {"offset": 0, "size": len(rows), "max": 500, "total": len(rows)},
    }
    result = sdk.audits.privileged_activity(41, start=start, end=end)
    assert [e.id for e in result.events] == [second, first]
    assert set(result.unresolved) == {
        "duplicate_event",
        "unstable_order",
        "missing_outcome",
        "missing_actor",
        "missing_object",
        "invalid_event_id",
        "invalid_or_outside_window",
        "unrecognized_activity_type",
        "unrecognized_object_type",
    }


def test_activity_requires_explicit_window_and_valid_pages(sdk, mock_http):
    read = sdk.audits.privileged_activity
    start = "2025-01-01T00:00:00Z"
    end = "2025-01-02T00:00:00Z"
    with pytest.raises(ValueError, match="timezone"):
        read(41, start=start[:-1], end=end)
    with pytest.raises(ValueError, match="before"):
        read(41, start=end, end=start)
    with pytest.raises(ValueError, match="UUID"):
        read(41, start=start, end=end, approved_event_ids=["invalid"])
    mock_http.get.side_effect = [
        {"activity": []},
        {"activity": [], "meta": {"offset": 0, "max": 500, "size": 0, "total": 1000}},
    ]
    assert read(41, start=start, end=end).unresolved == ["invalid_page"]
    assert read(41, start=start, end=end).unresolved == ["event_limit", "inconsistent_total"]
