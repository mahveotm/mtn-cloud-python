# Tasks, workflows and jobs

`cloud.tasks`, `cloud.workflows`, `cloud.execute_schedules` and `cloud.jobs`
support `list()`, `iter_all()`, `get(id)`, `get_by_name(name)`, `create()`,
`update(id, ...)` and `delete(id)`. Lookups require one exact match.
Creation and update return typed objects. Deletion reports acceptance.
To list all matches across pages, use `tasks.iter_all(exact_name="inventory")`
or `workflows.iter_all(exact_name="inventory")`. Matching is case-sensitive.

Tasks, workflows and jobs inherit `default_labels` on creation.
Preview the combined labels with `cloud.config.effective_labels(["nightly"])`.
During updates, omitting `labels` leaves existing labels alone. Supplying
`labels=[]` sends only the configured defaults.

## Prepare a job

The following example creates records with an existing repository ID and
instance ID. Supply an immutable commit in `revision`. The schedule and job
start disabled. Review the task and target before enabling them.

```python
from mtn_cloud.models import WorkflowTask

task = cloud.tasks.create(
    "collect-version",
    task_type="shell",
    execute_target="resource",
    source_type="repository",
    repository_id=repository_id,
    content_path="scripts/version.sh",
    content_ref=revision,
)
workflow = cloud.workflows.create(
    "inventory",
    workflow_type="operation",
    tasks=[WorkflowTask(task_id=task.id)],
)
schedule = cloud.execute_schedules.create(
    "nightly", cron="0 2 * * *", timezone="Africa/Lagos",
)
job = cloud.jobs.create(
    "nightly-inventory",
    workflow_id=workflow.id,
    target_type="instance",
    targets=[instance_id],
    schedule_mode="schedule",
    execute_schedule_id=schedule.id,
)
```

## Task inputs

Use `tasks.create(name, task_type=..., ...)`. On read, `task.type` returns the
corresponding Python name, or `None` for an unknown MTN code. Inspect
`task.task_type.code` for the API code. On `tasks.update(id, ...)`
supply the source and options for the existing type again. The SDK reads
the type before writing. MTN may omit scripts and options from reads.
Store the source separately and pass a credential ID for remote authentication.

| Task type | Inputs |
| --- | --- |
| `shell` | Source, optional `sudo` and remote options |
| `powershell` | Source, optional `elevated` and remote options |
| `python` | Source, optional `python_binary`, `python_args`, `python_additional_packages` |
| `email` | Source and `email_address`, optional `subject`, `skip_wrapped_template` |
| `ansible` | `playbook`, optional `git_id`, `git_ref`, `tags`, `skip_tags`, `options` |
| `nested_workflow` | `operational_workflow_id` or unique `operational_workflow_name` |
| `write_attributes` | `attributes` as a dictionary |
| `restart` | Common options |

- Pass `source_type="local"` with `content`, `"url"` with `content_path`,
  or `"repository"` with `content_path` and optional `repository_id` and `content_ref`.
- Common options include `code`, `labels`, `visibility`, `allow_custom_config`,
  `retryable`, `retry_count`, `retry_delay_seconds`, `continue_on_error` and
  `execute_target` (`resource`, `remote`, `local`). Shell, PowerShell and Python
  also accept `result_type` (`value`, `keyValue`, `json`).
- Remote shell and PowerShell tasks accept `host`, `port` and either
  `credential_id` or inline `username` and `password`.

Omit `tasks` when creating an empty workflow.
For `workflow_type="operation"`, the default task phase is `operation`.
For `"provision"`, set each step's `phase` to `configure`, `preProvision`,
`provision`, `postProvision`, `start`, `stop`, `preDeploy`, `deploy`,
`reconfigure`, `teardown`, `shutdown` or `startup`. A supplied `tasks` list
replaces the full sequence in the order provided.

## Targets and execution

Each job takes one `task_id` or `workflow_id`. Use `custom_config` for task
jobs and `custom_options` for workflows. Choose `target_type="instance"` with
`targets` as instance IDs, `"instance-label"` with `instance_label`, or
`"appliance"`. A job defaults to `schedule_mode="manual"`. For a one-time
job, use `schedule_mode="date_time"` with a `date_time` timestamp.

To run a reviewed workflow immediately and follow its exact execution ID,
use the following calls. They submit work to MTN.

```python
receipt = cloud.workflows.execute(
    workflow.id, target_type="instance", targets=[instance_id]
)
run = cloud.jobs.wait_for_execution(receipt.id)
print(run.id, run.status)
```

`tasks.execute()` also returns a receipt. Resume with `jobs.get_execution(id)`
or `jobs.wait_for_execution(id, timeout=300, interval=5)`. Inspect the status
for failures. A timeout leaves the remote execution running or unconfirmed.

`jobs.execute(job.id, expected_instance_ids=[instance_id])` checks the stored
target set before submission and returns an acknowledgement. To observe a
new run, read the previous `last_run` first, then call
`jobs.wait_for_run(job.id, after=previous.last_run)` and inspect `last_result`.
Concurrent runs can advance the same timestamp. Check execution history
before retrying an interrupted request.
