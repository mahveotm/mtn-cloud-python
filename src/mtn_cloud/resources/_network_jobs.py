"""Read completion evidence from MTN's network editor jobs."""

from __future__ import annotations

from typing import Any

from mtn_cloud.exceptions import MTNCloudError, NotFoundError
from mtn_cloud.http import HTTPClient
from mtn_cloud.resources.base import wait_for


def task_output(http: HTTPClient, job_id: int, *, timeout: float = 240) -> str:
    """Return one unambiguous executeTask result without logging arbitrary output."""
    if type(job_id) is not int or job_id <= 0:
        raise MTNCloudError("Network operation returned no job ID. Inspect MTN before retrying.")

    def read() -> dict[str, Any]:
        try:
            job = http.get(f"/job-executions/{job_id}", sensitive=True).get("jobExecution")
        except NotFoundError:
            return {}
        if not isinstance(job, dict) or job.get("id") != job_id:
            raise MTNCloudError(f"Unexpected job identity for network operation {job_id}.")
        return job

    job = wait_for(
        read,
        lambda j: j.get("status") not in {None, "", "new", "queued", "pending", "running"},
        description=f"network operation {job_id}",
        timeout=timeout,
        interval=2,
    )
    if job["status"] not in {"complete", "success"}:
        raise MTNCloudError(f"Network operation {job_id} failed. Inspect the job in MTN.")
    outputs = [
        event.get("output")
        for event in (job.get("process") or {}).get("events") or []
        if (event.get("processType") or {}).get("code") == "executeTask" and event.get("output")
    ]
    if len(outputs) != 1 or not isinstance(outputs[0], str):
        raise MTNCloudError(f"Expected one task result for job {job_id}.")
    return outputs[0]
