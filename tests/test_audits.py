"""Completeness and conflict reporting for caller-visible evidence."""

from mtn_cloud.exceptions import ForbiddenError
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
