"""Automation metadata. Scripts, passwords and custom job configuration stay write-only."""

from datetime import datetime

from pydantic import AliasChoices, AliasPath, Field, field_validator

from mtn_cloud.models.base import BaseModel, Resource

TASK_TYPE_CODES = {
    "shell": "script",
    "python": "jythonTask",
    "powershell": "winrmTask",
    "ansible": "ansibleTask",
    "restart": "restartTask",
    "email": "email",
    "write_attributes": "writeAttributes",
    "nested_workflow": "nestedWorkflow",
}


class TaskType(BaseModel):
    code: str
    name: str | None = None


class Task(Resource):
    """An executable task, including its API type and retry policy."""

    task_type: TaskType | None = Field(default=None, alias="taskType")
    code: str | None = None
    labels: list[str] = Field(default_factory=list)
    execute_target: str | None = Field(default=None, alias="executeTarget")
    result_type: str | None = Field(default=None, alias="resultType")
    retryable: bool | None = None
    retry_count: int | None = Field(default=None, alias="retryCount")
    retry_delay_seconds: int | None = Field(default=None, alias="retryDelaySeconds")
    continue_on_error: bool | None = Field(default=None, alias="continueOnError")
    allow_custom_config: bool | None = Field(default=None, alias="allowCustomConfig")
    visibility: str | None = None

    @property
    def type(self) -> str | None:
        """The task_type accepted by tasks.create, or None for an unrecognized code."""
        if self.task_type is None:
            return None
        return next(
            (kind for kind, code in TASK_TYPE_CODES.items() if code == self.task_type.code), None
        )


class WorkflowTask(BaseModel):
    """A workflow step. The API returns the task ID in a nested object."""

    task_id: int = Field(
        gt=0, strict=True, validation_alias=AliasChoices("taskId", AliasPath("task", "id"))
    )
    phase: str = Field(alias="taskPhase", default="operation")
    order: int | None = Field(default=None, alias="taskOrder")


class Workflow(Resource):
    """An operational or provisioning workflow ordered by MTN taskOrder."""

    type: str | None = None
    description: str | None = None
    labels: list[str] = Field(default_factory=list)
    visibility: str | None = None
    platform: str | None = None
    allow_custom_config: bool | None = Field(default=None, alias="allowCustomConfig")
    tasks: list[WorkflowTask] | None = Field(default=None, alias="taskSetTasks")

    @field_validator("tasks")
    @classmethod
    def _order_tasks(cls, tasks: list[WorkflowTask] | None) -> list[WorkflowTask] | None:
        if tasks and all(step.order is not None for step in tasks):
            return sorted(tasks, key=lambda step: step.order or 0)
        return tasks


class ExecuteSchedule(Resource):
    """A cron schedule for jobs."""

    description: str | None = None
    enabled: bool | None = None
    cron: str | None = None
    timezone: str | None = Field(default=None, alias="scheduleTimezone")
    visibility: str | None = None
    schedule_type: str | None = Field(default=None, alias="scheduleType")


class JobTarget(BaseModel):
    """A reference to a target. refId identifies the VM, id the association."""

    ref_id: int = Field(alias="refId")
    target_type: str | None = Field(default=None, alias="targetType")
    name: str | None = None


class Job(Resource):
    """Job metadata with the most recent observed run."""

    labels: list[str] = Field(default_factory=list)
    enabled: bool | None = None
    task: Resource | None = None
    workflow: Resource | None = None
    target_type: str | None = Field(default=None, alias="targetType")
    instance_label: str | None = Field(default=None, alias="instanceLabel")
    targets: list[JobTarget] | None = None
    schedule_mode: str | int | None = Field(default=None, alias="scheduleMode")
    date_time: str | None = Field(default=None, alias="dateTime")
    status: str | None = None
    last_run: datetime | None = Field(default=None, alias="lastRun")
    last_result: str | None = Field(default=None, alias="lastResult")


class JobExecution(Resource):
    """Receipt or observed execution status. Output data may contain secrets and is omitted."""

    job: Resource | None = None
    process_id: str | int | None = Field(default=None, alias="processId")
    start_date: datetime | None = Field(default=None, alias="startDate")
    end_date: datetime | None = Field(default=None, alias="endDate")
    status: str | None = None
    duration: int | None = None
