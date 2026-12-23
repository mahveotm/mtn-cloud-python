"""Wire contracts for workflows, monitoring and credential handling."""

import pytest

from mtn_cloud.models.automation import WorkflowTask
from mtn_cloud.resources.automation import JobsResource, WorkflowsResource
from mtn_cloud.resources.identity import CredentialsResource, CypherResource
from mtn_cloud.resources.monitoring import MonitoringAlertsResource


def test_workflow_order_and_job_targets(mock_http):
    mock_http.post.side_effect = [{"taskSet": {"id": 3}}, {"job": {"id": 4}}]
    workflow = WorkflowsResource(mock_http).create(
        "ops", workflow_type="operation", tasks=[WorkflowTask(task_id=8), WorkflowTask(task_id=5)]
    )
    assert mock_http.post.call_args.kwargs["json"]["taskSet"]["tasks"] == [
        {"taskId": 8, "taskPhase": "operation"},
        {"taskId": 5, "taskPhase": "operation"},
    ]
    jobs = JobsResource(mock_http)
    jobs.create("manual", workflow_id=workflow.id, target_type="instance", targets=[9])
    assert mock_http.post.call_args.kwargs["json"]["job"]["targets"] == [{"refId": 9}]
    with pytest.raises(ValueError, match="exactly one"):
        jobs.create("invalid", task_id=5, workflow_id=workflow.id, target_type="appliance")
    assert mock_http.post.call_count == 2


def test_cypher_value_flows_only_to_the_credential_write(mock_http):
    cypher = CypherResource(mock_http)
    with pytest.raises(ValueError):
        cypher.get("../password/random")
    mock_http.get.assert_not_called()
    mock_http.get.return_value = {"cypher": {"id": 1, "itemKey": "secret/app"}, "data": "private"}
    entry = cypher.get("app")
    assert "private" not in entry.model_dump_json()
    mock_http.post.return_value = {"credential": {"id": 2, "password": "private"}}
    credential = CredentialsResource(mock_http).create(
        "app", credential_type="api-key", api_key=entry.value
    )
    assert mock_http.post.call_args.kwargs["sensitive"]
    assert mock_http.post.call_args.kwargs["json"]["credential"]["password"] == "private"
    assert "private" not in credential.model_dump_json()


def test_alert_membership_shapes_and_explicit_clear(mock_http):
    mock_http.put.return_value = {"alert": {"id": 7, "contacts": [1, {"id": 2}]}}
    alert = MonitoringAlertsResource(mock_http).update(7, check_ids=[], contact_ids=[1, 2])
    assert mock_http.put.call_args.kwargs["json"]["alert"] == {
        "contacts": [{"id": 1}, {"id": 2}],
        "checks": [],
    }
    assert alert.contact_ids == [1, 2]


def test_contact_webhook_requires_explicit_read(managed_api, mock_http):
    from mtn_cloud.exceptions import MTNCloudError

    contacts = managed_api.contacts
    saved = contacts.create("team", slack_hook="private")
    assert "private" not in saved.model_dump_json()
    mock_http.get.side_effect = [
        {"contact": {"id": 1, "slackHook": "private"}},
        {"contact": {"id": 1}},
        {"contact": {"id": 2}},
    ]
    assert contacts.get_slack_hook(1).get_secret_value() == "private"
    contacts.update(1, slack_hook="")
    assert contacts.get_slack_hook(1) is None
    with pytest.raises(MTNCloudError, match="ID"):
        contacts.get_slack_hook(1)


def test_monitoring_check_group_and_alert(managed_api, mock_http):
    checks = managed_api.monitoring_checks
    with pytest.raises(ValueError, match="60000"):
        checks.create("web", check_type="http", check_interval=60)
    check = checks.create("web", check_type="http", check_interval=60000)
    checks.update(check.id, active=True)
    mock_http.get.return_value = {
        "check": {"id": 1, "lastCheckStatus": "ok", "lastRunDate": "2026-01-01T00:00:00Z"}
    }
    assert checks.wait_for_run(1, after=None).last_check_status == "ok"
    groups = managed_api.monitoring_groups
    with pytest.raises(ValueError, match="Duplicate"):
        groups.create("web", check_ids=[1, 1])
    group = groups.create("web", check_ids=[1], min_happy=1)
    groups.update(group.id, check_ids=[], min_happy=0)
    assert mock_http.put.call_args.kwargs["json"]["checkGroup"] == {"minHappy": 0, "checks": []}
    alerts = managed_api.monitoring_alerts
    with pytest.raises(ValueError, match="all_checks"):
        alerts.create("web", all_checks=True, group_ids=[1])
    alerts.create("web", group_ids=[1], contact_ids=[2])
    assert mock_http.post.call_args.kwargs["json"]["alert"]["contacts"] == [{"id": 2}]
