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
