"""Ordered workflows, tasks, cron schedules, jobs and execution tracking."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal, TypeVar

from pydantic import SecretStr, TypeAdapter, ValidationError
from typing_extensions import TypedDict, Unpack

from mtn_cloud.exceptions import MTNCloudError, NotFoundError
from mtn_cloud.models.automation import (
    TASK_TYPE_CODES,
    ExecuteSchedule,
    Job,
    JobExecution,
    Task,
    Workflow,
    WorkflowTask,
)
from mtn_cloud.resources._defaults import merge_labels
from mtn_cloud.resources._managed import ManagedResource, fields, positive_id, secret, unique_ids
from mtn_cloud.resources.base import wait_for

_Task = TypeVar("_Task", Task, Workflow)

_PROVISION_PHASES = {
    "configure",
    "preProvision",
    "provision",
    "postProvision",
    "start",
    "stop",
    "preDeploy",
    "deploy",
    "reconfigure",
    "teardown",
    "shutdown",
    "startup",
}


class TaskOptions(TypedDict, total=False):
    """Keyword options accepted by task writes. Some fields are specific to the task type."""

    code: str
    labels: list[str]
    execute_target: Literal["resource", "remote", "local"]
    result_type: Literal["value", "keyValue", "json"]
    retryable: bool
    retry_count: int
    retry_delay_seconds: int
    continue_on_error: bool
    allow_custom_config: bool
    visibility: Literal["public", "private"]
    credential_id: int
    source_type: Literal["local", "url", "repository"]
    content: str
    content_path: str
    content_ref: str
    repository_id: int
    sudo: bool
    elevated: bool
    host: str
    port: int | str
    username: str
    password: str | SecretStr
    python_binary: str
    python_args: str
    python_additional_packages: str
    git_id: int
    git_ref: str
    playbook: str
    tags: str
    skip_tags: str
    options: str
    email_address: str
    subject: str
    skip_wrapped_template: bool
    attributes: dict[str, Any]
    operational_workflow_id: int
    operational_workflow_name: str


_TASK_OPTIONS = TypeAdapter(TaskOptions)
_TASK_FIELDS = {
    "code": "code",
    "execute_target": "executeTarget",
    "retryable": "retryable",
    "retry_count": "retryCount",
    "retry_delay_seconds": "retryDelaySeconds",
    "continue_on_error": "continueOnError",
    "allow_custom_config": "allowCustomConfig",
    "visibility": "visibility",
}
_FILE_FIELDS = {
    "local": {"content"},
    "url": {"content_path"},
    "repository": {"content_path", "content_ref", "repository_id"},
}
_TYPE_OPTIONS: dict[str, dict[str, str]] = {
    "shell": {"sudo": "shell.sudo"},
    "powershell": {"elevated": "winrm.elevated"},
    "python": {
        "python_binary": "pythonBinary",
        "python_args": "pythonArgs",
        "python_additional_packages": "pythonAdditionalPackages",
    },
    "email": {
        "email_address": "emailAddress",
        "subject": "emailSubject",
        "skip_wrapped_template": "emailSkipTemplate",
    },
    "ansible": {
        "git_id": "ansibleGitId",
        "git_ref": "ansibleGitRef",
        "playbook": "ansiblePlaybook",
        "tags": "ansibleTags",
        "skip_tags": "ansibleSkipTags",
        "options": "ansibleOptions",
    },
    "write_attributes": {"attributes": "writeAttributes.attributes"},
    "nested_workflow": {},
    "restart": {},
}


def _targets(
    target_type: str,
    targets: list[int] | None,
    instance_label: str | None,
    *,
    immediate: bool = False,
) -> dict[str, Any]:
    if target_type != "instance" and targets is not None:
        raise ValueError("Only instance targets accept an explicit list of IDs.")
    if target_type != "instance-label" and instance_label is not None:
        raise ValueError("instance_label requires target_type='instance-label'.")
    body: dict[str, Any] = {"targetType": target_type}
    if target_type == "instance":
        if not targets:
            raise ValueError("Specify at least one target instance ID.")
        ids = unique_ids(targets)
        if immediate:
            body["instances"] = ids
        else:
            body["targets"] = [{"refId": i} for i in ids]
    elif target_type == "instance-label":
        if not instance_label or not instance_label.strip():
            raise ValueError("Specify a nonempty instance_label.")
        body["instanceLabel"] = instance_label
    elif target_type != "appliance":
        raise ValueError("Unknown target type.")
    return body


class _ExecutableResource(ManagedResource[_Task]):
    _sensitive = True

    def execute(
        self,
        resource_id: int,
        *,
        target_type: str,
        targets: list[int] | None = None,
        instance_label: str | None = None,
        name: str | None = None,
        custom_options: dict[str, str] | None = None,
        custom_config: str | None = None,
    ) -> JobExecution:
        """Submit one execution. Use jobs.wait_for_execution(receipt.id) to track it."""
        self._http.require_verified_https()
        job = _targets(target_type, targets, instance_label, immediate=True)
        job.update(fields(name=name, customOptions=custom_options, customConfig=custom_config))
        result = self._http.post(
            f"{self._path}/{positive_id(resource_id)}/execute", json={"job": job}, sensitive=True
        )
        try:
            receipt = JobExecution.model_validate({**result["jobExecution"], "job": result["job"]})
            if receipt.job and receipt.job.id > 0 and receipt.id > 0:
                return receipt
        except (KeyError, TypeError, ValidationError):
            pass
        raise MTNCloudError("Unconfirmed execution. Inspect job history before retrying.")


class TasksResource(_ExecutableResource[Task]):
    """Create tasks from inline, URL, repository or type-specific inputs."""

    _path, _item_key, _list_key = "/tasks", "task", "tasks"
    _model, _name = Task, "task"

    def _nested_workflow(self, workflow_id: int | None, name: str | None) -> dict[str, str]:
        if workflow_id is None and not name:
            raise ValueError("Specify an operational workflow ID or name.")
        if workflow_id is not None:
            positive_id(workflow_id)
        response = self._http.get("/options/operationWorkflows", params={"max": 1000})
        options = response.get("data")
        if not isinstance(options, list):
            raise MTNCloudError("Invalid operational workflow inventory.")
        meta = response.get("meta")
        total = meta.get("total") if isinstance(meta, dict) else None
        truncated = total != len(options) if total is not None else len(options) >= 1000
        matches = [
            item
            for item in options
            if isinstance(item, dict)
            and type(item.get("value")) is int
            and item["value"] > 0
            and isinstance(item.get("name"), str)
            and item["name"]
            and (workflow_id is None or workflow_id == item["value"])
            and (name is None or name == item["name"])
        ]
        if len(matches) != 1 or (workflow_id is None and truncated):
            raise ValueError(
                "Cannot identify exactly one eligible operational workflow. Check its ID."
            )
        return {
            "operationalWorkflowId": str(matches[0]["value"]),
            "operationalWorkflowName": matches[0]["name"],
        }

    def _body(
        self, name: str, kind: str, options: TaskOptions, *, creating: bool = False
    ) -> dict[str, Any]:
        if kind not in TASK_TYPE_CODES:
            raise ValueError("Unknown task type.")
        try:
            validated = _TASK_OPTIONS.validate_python(options, strict=True, extra="forbid")
        except ValidationError as exc:
            invalid = sorted({str(error["loc"][0]) for error in exc.errors() if error["loc"]})
            raise ValueError(f"Invalid task options: {', '.join(invalid)}.") from None
        args: dict[str, Any] = dict(validated)
        body: dict[str, Any] = {"name": name, "taskType": {"code": TASK_TYPE_CODES[kind]}}
        if creating or "labels" in args:
            labels = merge_labels(self._http, args.pop("labels", None))
            if labels is not None:
                body["labels"] = labels
        for field, wire_key in _TASK_FIELDS.items():
            if field in args:
                body[wire_key] = args.pop(field)
        if any(body.get(field, 0) < 0 for field in ("retryCount", "retryDelaySeconds")):
            raise ValueError("Retry count and delay cannot be negative.")
        if "credential_id" in args:
            body["credential"] = {"id": positive_id(args.pop("credential_id"))}
        if kind in {"shell", "powershell", "python"} and "result_type" in args:
            body["resultType"] = args.pop("result_type")
        if kind in {"shell", "powershell", "python", "email"}:
            source = args.pop("source_type", None)
            if source not in _FILE_FIELDS:
                raise ValueError("Specify a local, url or repository source_type.")
            required = "content" if source == "local" else "content_path"
            if not args.get(required):
                raise ValueError(f"{source} source requires {required}.")
            file = {"sourceType": source}
            for field in _FILE_FIELDS[source]:
                if field in args:
                    key = {
                        "content": "content",
                        "content_path": "contentPath",
                        "content_ref": "contentRef",
                        "repository_id": "repository",
                    }[field]
                    value = args.pop(field)
                    file[key] = {"id": positive_id(value)} if field == "repository_id" else value
            body["file"] = file
        for task_type, required in (
            ("ansible", "playbook"),
            ("email", "email_address"),
            ("write_attributes", "attributes"),
        ):
            if kind == task_type and not args.get(required):
                raise ValueError(f"{kind} requires {required}.")
        opts: dict[str, Any] = {}
        if kind == "nested_workflow":
            opts.update(
                self._nested_workflow(
                    args.pop("operational_workflow_id", None),
                    args.pop("operational_workflow_name", None),
                )
            )
        if kind in {"shell", "powershell"} and body.get("executeTarget") == "remote":
            if "credential" in body and ("password" in args or "username" in args):
                raise ValueError("Choose a stored credential or inline remote authentication.")
            for field in ("host", "port", "username", "password"):
                if field in args:
                    value = args.pop(field)
                    opts[field] = secret(value) if field == "password" else str(value)
        for field, wire_key in _TYPE_OPTIONS[kind].items():
            if field not in args:
                continue
            value = args.pop(field)
            if field in {"sudo", "elevated", "skip_wrapped_template"}:
                value = "on" if value else "off"
            elif field == "attributes":
                value = json.dumps(value, allow_nan=False)
            elif field == "git_id":
                value = positive_id(value)
            opts[wire_key] = value
        if args:
            raise ValueError(
                f"Options do not apply to this task or source: {', '.join(sorted(args))}."
            )
        if opts:
            body["taskOptions"] = opts
        return body

    def create(self, name: str, *, task_type: str, **options: Unpack[TaskOptions]) -> Task:
        self._http.require_verified_https()
        return self._add(self._body(name, task_type, options, creating=True))

    def update(
        self, task_id: int, *, name: str | None = None, **options: Unpack[TaskOptions]
    ) -> Task:
        """Submit the full task definition, including its source. Type is immutable."""
        self._http.require_verified_https()
        current = self.get(task_id)
        kind = current.type
        if not kind:
            raise MTNCloudError("Cannot determine a supported task type.")
        return self._change(
            task_id, self._body(name if name is not None else current.name or "", kind, options)
        )


def _workflow_body(
    workflow_type: str | None,
    tasks: list[WorkflowTask] | None,
    name: str | None,
    description: str | None,
    labels: list[str] | None,
    visibility: str | None,
    platform: str | None,
    allow_custom_config: bool | None,
) -> dict[str, Any]:
    if visibility not in {None, "private", "public"} or platform not in {
        None,
        "all",
        "linux",
        "macos",
        "windows",
    }:
        raise ValueError("Invalid workflow visibility or platform.")
    body = fields(
        name=name,
        description=description,
        labels=labels,
        type=workflow_type,
        visibility=visibility,
        platform=platform,
        allowCustomConfig=allow_custom_config,
    )
    if tasks is not None:
        if workflow_type not in {"operation", "provision"}:
            raise ValueError("Workflow type must be operation or provision.")
        phases = {"operation"} if workflow_type == "operation" else _PROVISION_PHASES
        steps = [WorkflowTask.model_validate(task) for task in tasks]
        if any(step.phase not in phases for step in steps):
            raise ValueError(f"Invalid task phase for {workflow_type} workflow.")
        body["tasks"] = [{"taskId": step.task_id, "taskPhase": step.phase} for step in steps]
    return body


class WorkflowsResource(_ExecutableResource[Workflow]):
    """Ordered task sets; phases are validated against the workflow type."""

    _path, _item_key, _list_key = "/task-sets", "taskSet", "taskSets"
    _model, _name = Workflow, "workflow"

    def create(
        self,
        name: str,
        *,
        workflow_type: str,
        tasks: list[WorkflowTask] | None = None,
        description: str | None = None,
        labels: list[str] | None = None,
        visibility: str | None = None,
        platform: str | None = None,
        allow_custom_config: bool | None = None,
    ) -> Workflow:
        return self._add(
            _workflow_body(
                workflow_type,
                tasks if tasks is not None else [],
                name,
                description,
                merge_labels(self._http, labels),
                visibility,
                platform,
                allow_custom_config,
            )
        )

    def update(
        self,
        workflow_id: int,
        *,
        name: str | None = None,
        tasks: list[WorkflowTask] | None = None,
        description: str | None = None,
        labels: list[str] | None = None,
        visibility: str | None = None,
        platform: str | None = None,
        allow_custom_config: bool | None = None,
    ) -> Workflow:
        """Setting tasks replaces the ordered list. Omit to leave it untouched."""
        kind = self.get(workflow_id).type if tasks is not None else None
        return self._change(
            workflow_id,
            _workflow_body(
                kind,
                tasks,
                name,
                description,
                merge_labels(self._http, labels) if labels is not None else None,
                visibility,
                platform,
                allow_custom_config,
            ),
        )


def _schedule(
    name: str | None,
    cron: str | None,
    timezone: str | None,
    description: str | None,
    enabled: bool | None,
    visibility: str | None,
) -> dict[str, Any]:
    if visibility not in {None, "private", "public"}:
        raise ValueError("Invalid schedule visibility.")
    if any(item is not None and not item.strip() for item in (cron, timezone)):
        raise ValueError("Cron and timezone cannot be blank.")
    body = fields(
        name=name,
        description=description,
        cron=cron,
        scheduleTimezone=timezone,
        enabled=enabled,
        visibility=visibility,
    )
    if body:
        body["scheduleType"] = "execute"
    return body


class ExecuteSchedulesResource(ManagedResource[ExecuteSchedule]):
    """Cron schedules for job execution, disabled by default on creation."""

    _path, _item_key, _list_key = "/execute-schedules", "schedule", "schedules"
    _model, _name = ExecuteSchedule, "execute schedule"

    def create(
        self,
        name: str,
        *,
        cron: str,
        timezone: str,
        description: str | None = None,
        enabled: bool = False,
        visibility: str | None = None,
    ) -> ExecuteSchedule:
        return self._add(_schedule(name, cron, timezone, description, enabled, visibility))

    def update(
        self,
        schedule_id: int,
        *,
        name: str | None = None,
        cron: str | None = None,
        timezone: str | None = None,
        description: str | None = None,
        enabled: bool | None = None,
        visibility: str | None = None,
    ) -> ExecuteSchedule:
        return self._change(
            schedule_id, _schedule(name, cron, timezone, description, enabled, visibility)
        )


def _job_schedule(
    mode: str | None, date_time: str | None, execute_schedule_id: int | None
) -> dict[str, Any]:
    if (mode == "date_time") != (date_time is not None):
        raise ValueError("date_time and schedule_mode='date_time' must be set together.")
    if (mode == "schedule") != (execute_schedule_id is not None):
        raise ValueError("execute_schedule_id and schedule_mode='schedule' must be set together.")
    if execute_schedule_id is not None:
        return {"scheduleMode": str(positive_id(execute_schedule_id))}
    if date_time is not None:
        if not date_time.strip():
            raise ValueError("date_time cannot be empty.")
        return {"scheduleMode": "dateTime", "dateTime": date_time}
    if mode not in {None, "manual"}:
        raise ValueError("Unknown schedule_mode.")
    return fields(scheduleMode=mode)


def _job_action(
    task_id: int | None,
    workflow_id: int | None,
    custom_config: str | None,
    custom_options: dict[str, str] | None,
) -> dict[str, Any]:
    if (task_id is None) == (workflow_id is None):
        raise ValueError("Specify exactly one of task_id and workflow_id.")
    if task_id is not None:
        if custom_options is not None:
            raise ValueError("custom_options applies only to workflow jobs.")
        return fields(task={"id": positive_id(task_id)}, customConfig=custom_config)
    if custom_config is not None or workflow_id is None:
        raise ValueError("custom_config applies only to task jobs.")
    return fields(workflow={"id": positive_id(workflow_id)}, customOptions=custom_options)


class JobsResource(ManagedResource[Job]):
    """Manage jobs and distinguish an accepted execution from a completed run."""

    _path, _item_key, _list_key = "/jobs", "job", "jobs"
    _model, _name = Job, "job"
    _sensitive = True

    def create(
        self,
        name: str,
        *,
        target_type: str,
        targets: list[int] | None = None,
        instance_label: str | None = None,
        task_id: int | None = None,
        workflow_id: int | None = None,
        enabled: bool = False,
        labels: list[str] | None = None,
        schedule_mode: str = "manual",
        date_time: str | None = None,
        execute_schedule_id: int | None = None,
        custom_config: str | None = None,
        custom_options: dict[str, str] | None = None,
    ) -> Job:
        """Create a disabled, manual job by default. Choose exactly one task or workflow."""
        self._http.require_verified_https()
        body = fields(name=name, labels=merge_labels(self._http, labels), enabled=enabled)
        body.update(_job_action(task_id, workflow_id, custom_config, custom_options))
        body.update(_job_schedule(schedule_mode, date_time, execute_schedule_id))
        body.update(_targets(target_type, targets, instance_label))
        return self._add(body)

    def update(
        self,
        job_id: int,
        *,
        name: str | None = None,
        target_type: str | None = None,
        targets: list[int] | None = None,
        instance_label: str | None = None,
        task_id: int | None = None,
        workflow_id: int | None = None,
        enabled: bool | None = None,
        labels: list[str] | None = None,
        schedule_mode: str | None = None,
        date_time: str | None = None,
        execute_schedule_id: int | None = None,
        custom_config: str | None = None,
        custom_options: dict[str, str] | None = None,
    ) -> Job:
        self._http.require_verified_https()
        body = fields(
            name=name,
            labels=merge_labels(self._http, labels) if labels is not None else None,
            enabled=enabled,
        )
        body.update(_job_schedule(schedule_mode, date_time, execute_schedule_id))
        if target_type is not None or targets is not None or instance_label is not None:
            body.update(_targets(target_type or "", targets, instance_label))
        if any(v is not None for v in (task_id, workflow_id, custom_config, custom_options)):
            action = _job_action(task_id, workflow_id, custom_config, custom_options)
            current = self.get(job_id)
            if (current.task is None) != (task_id is None) or (current.workflow is None) != (
                workflow_id is None
            ):
                raise ValueError("Cannot switch between task and workflow jobs.")
            body.update(action)
        return self._change(job_id, body)

    def execute(self, job_id: int, *, expected_instance_ids: list[int] | None = None) -> bool:
        """Submit once, optionally checking the exact instance targets before running."""
        if expected_instance_ids is not None:
            ids = unique_ids(expected_instance_ids)
            current = self.get(job_id)
            if (
                not ids
                or current.target_type != "instance"
                or any(
                    target.target_type not in (None, "instance") for target in current.targets or []
                )
                or sorted(target.ref_id for target in current.targets or []) != sorted(ids)
            ):
                raise ValueError("Job targets do not match the expected instance IDs.")
        result = self._http.put(f"/jobs/{positive_id(job_id)}/execute", sensitive=True)
        if result.get("success") is not True:
            raise MTNCloudError("Unconfirmed job execution. Inspect history before retrying.")
        return True

    def wait_for_run(
        self, job_id: int, *, after: datetime | None, timeout: float = 300, interval: float = 5
    ) -> Job:
        """Wait for a newer run with a result, including errors. Pass the prior last_run."""
        return wait_for(
            lambda: self.get(job_id),
            lambda job: (
                job.last_run is not None
                and (after is None or job.last_run > after)
                and bool(job.last_result)
            ),
            timeout=timeout,
            interval=interval,
            description=f"a new run of job {job_id}",
        )

    def get_execution(self, execution_id: int) -> JobExecution:
        """Read a single execution by receipt ID."""
        result = self._http.get(f"/job-executions/{positive_id(execution_id)}", sensitive=True)
        try:
            run = JobExecution.model_validate(result.get("jobExecution"))
        except ValidationError:
            raise MTNCloudError("Invalid job execution response.") from None
        if run.id != execution_id:
            raise MTNCloudError("Unexpected job execution ID.")
        return run

    def wait_for_execution(
        self, execution_id: int, *, timeout: float = 300, interval: float = 5
    ) -> JobExecution:
        """Return the terminal result, including failure, for this exact execution."""

        def read() -> JobExecution | None:
            try:
                return self.get_execution(execution_id)
            except NotFoundError:
                # The execution can become visible after the submission returns.
                return None

        terminal = {"success", "error", "failed", "cancelled", "canceled", "complete", "completed"}
        result = wait_for(
            read,
            lambda run: (
                run is not None
                and (run.end_date is not None or (run.status or "").lower() in terminal)
            ),
            timeout=timeout,
            interval=interval,
            description=f"job execution {execution_id}",
        )
        assert result is not None
        return result
