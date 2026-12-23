"""Wire formats for task definitions and execution receipts."""

import json

import pytest

from mtn_cloud.exceptions import MTNCloudError, NotFoundError


def test_remote_task_preserves_source_and_credentials(managed_api, mock_http):
    tasks = managed_api.tasks
    task = tasks.create(
        "ops",
        task_type="shell",
        source_type="repository",
        repository_id=7,
        content_path="run.sh",
        labels=["ops"],
        execute_target="remote",
        credential_id=3,
        sudo=False,
        result_type="json",
        retry_count=0,
    )
    body = mock_http.post.call_args.kwargs["json"]["task"]
    assert task.type == "shell" and body["file"]["repository"] == {"id": 7}
    assert body["credential"] == {"id": 3} and body["taskOptions"] == {"shell.sudo": "off"}
    mock_http.get.return_value = {"task": dict(body, id=1)}
    tasks.update(
        1,
        source_type="local",
        content="date",
        execute_target="remote",
        host="server",
        port=22,
        username="ops",
        password="private",
    )
    sent = mock_http.put.call_args.kwargs
    assert sent["sensitive"] and sent["json"]["task"]["taskOptions"]["port"] == "22"
    with pytest.raises(ValueError, match="credential"):
        tasks.update(
            1,
            source_type="local",
            content="date",
            execute_target="remote",
            credential_id=7,
            password="private",
        )
    mock_http.put.assert_called_once()


def test_task_type_specific_options(managed_api, mock_http):
    tasks = managed_api.tasks
    tasks.create("tag", task_type="write_attributes", attributes={"a": 1})
    opts = mock_http.post.call_args.kwargs["json"]["task"]["taskOptions"]
    assert json.loads(opts["writeAttributes.attributes"]) == {"a": 1}
    tasks.create("deploy", task_type="ansible", git_id=3, playbook="site.yml")
    assert mock_http.post.call_args.kwargs["json"]["task"]["taskOptions"]["ansibleGitId"] == 3


def test_nested_workflow_requires_unambiguous_inventory(managed_api, mock_http):
    tasks = managed_api.tasks
    mock_http.get.return_value = {"data": [{"name": "ops", "value": 7}], "meta": {"total": 2}}
    with pytest.raises(ValueError, match="exactly one"):
        tasks.create("run", task_type="nested_workflow", operational_workflow_name="ops")
    tasks.create("run", task_type="nested_workflow", operational_workflow_id=7)
    assert mock_http.post.call_args.kwargs["json"]["task"]["taskOptions"] == {
        "operationalWorkflowId": "7",
        "operationalWorkflowName": "ops",
    }


@pytest.mark.parametrize(
    "kind,options,reason",
    [
        ("shell", {"source_type": "url"}, "content_path"),
        ("email", {"source_type": "local", "content": "body"}, "email_address"),
        ("restart", {"retry_count": -1}, "negative"),
        ("python", {"source_type": "local", "content": "pass", "sudo": True}, "do not apply"),
        ("restart", {"retryable": "yes"}, "Invalid task options"),
    ],
)
def test_invalid_task_options(sdk, mock_http, kind, options, reason):
    with pytest.raises(ValueError, match=reason):
        sdk.tasks.create("task", task_type=kind, **options)
    mock_http.post.assert_not_called()


def test_workflow_phase_and_partial_update(managed_api, mock_http):
    workflows = managed_api.workflows
    mock_http.get.return_value = {"taskSet": {"id": 1, "type": "provision"}}
    with pytest.raises(ValueError, match="phase"):
        workflows.update(1, tasks=[{"task_id": 7, "phase": "operation"}])
    workflows.update(1, tasks=[{"task_id": 7, "phase": "deploy"}], labels=["deploy"])
    assert mock_http.put.call_args.kwargs["json"]["taskSet"]["tasks"] == [
        {"taskId": 7, "taskPhase": "deploy"}
    ]
    workflows.update(1, description="")
    assert mock_http.put.call_args.kwargs["json"] == {"taskSet": {"description": ""}}


def test_schedule_and_task_job(managed_api, mock_http):
    schedules = managed_api.execute_schedules
    schedule = schedules.create("daily", cron="0 0 * * *", timezone="UTC")
    schedules.update(1, enabled=True)
    assert mock_http.put.call_args.kwargs["json"]["schedule"] == {
        "scheduleType": "execute",
        "enabled": True,
    }
    jobs = managed_api.jobs
    jobs.create(
        "run",
        target_type="instance-label",
        instance_label="ops",
        task_id=4,
        schedule_mode="schedule",
        execute_schedule_id=schedule.id,
    )
    row = mock_http.post.call_args.kwargs["json"]["job"]
    assert row["scheduleMode"] == "1" and row["instanceLabel"] == "ops"
    mock_http.get.return_value = {"job": dict(row, id=1)}
    jobs.update(
        1,
        target_type="appliance",
        task_id=5,
        schedule_mode="date_time",
        date_time="2030-01-01T00:00:00Z",
    )
    assert mock_http.put.call_args.kwargs["json"]["job"]["scheduleMode"] == "dateTime"
    with pytest.raises(ValueError, match="switch"):
        jobs.update(1, workflow_id=3)
    with pytest.raises(ValueError, match="execute_schedule_id"):
        jobs.update(1, schedule_mode="schedule")
    with pytest.raises(ValueError, match="blank"):
        schedules.update(1, cron=" ")


def test_immediate_execution_waits_for_receipt(sdk, mock_http, immediate_polling):
    mock_http.post.side_effect = [{"jobExecution": {"id": 3}, "job": {"id": 4}}, {}]
    receipt = sdk.tasks.execute(1, target_type="instance", targets=[2])
    assert mock_http.post.call_args.kwargs["json"]["job"]["instances"] == [2]
    mock_http.get.side_effect = [
        NotFoundError("pending"),
        {"jobExecution": {"id": 3, "status": "complete"}},
    ]
    assert sdk.jobs.wait_for_execution(receipt.id).status == "complete"
    with pytest.raises(MTNCloudError, match="Unconfirmed"):
        sdk.workflows.execute(2, target_type="appliance")
    assert mock_http.post.call_count == 2


def test_job_execution_verifies_targets(sdk, mock_http):
    mock_http.get.return_value = {
        "job": {
            "id": 1,
            "targetType": "instance",
            "targets": [{"refId": 2}],
            "lastRun": "2026-01-01T00:00:00Z",
            "lastResult": "ok",
        }
    }
    mock_http.put.return_value = {"success": True}
    with pytest.raises(ValueError, match="expected"):
        sdk.jobs.execute(1, expected_instance_ids=[3])
    assert sdk.jobs.execute(1, expected_instance_ids=[2])
    mock_http.put.assert_called_once_with("/jobs/1/execute", sensitive=True)
    assert sdk.jobs.wait_for_run(1, after=None).last_result == "ok"
