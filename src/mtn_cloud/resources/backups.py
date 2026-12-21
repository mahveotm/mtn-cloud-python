"""Resource manager for MTN Cloud backups."""

from __future__ import annotations

from typing import Any, List

from mtn_cloud.exceptions import MTNCloudError, NotFoundError, ResourceConflictError
from mtn_cloud.models.backup import Backup, BackupJob, BackupRestore, BackupResult, BackupType
from mtn_cloud.resources._managed import positive_id
from mtn_cloud.resources.base import BaseResource


class BackupsResource(BaseResource[Backup]):
    """
    Manage instance and storage backups.

    Backup jobs are defined in the console and executed on a schedule.
    This resource lets you list backups, check job status, and retrieve
    execution results.

    Example:
        # List all configured backups
        for backup in cloud.backups.list():
            print(f"{backup.name}: last run {backup.last_run}")

        # List backup jobs
        for job in cloud.backups.list_jobs():
            print(f"{job.name}: {job.cron_expression}")

        # Get execution results for a backup
        results = cloud.backups.list_results(backup_id=42)
    """

    _path = "/backups"
    _model = Backup
    _name = "backup"
    _list_key = "backups"
    _item_key = "backup"

    def list(
        self,
        max_results: int | None = None,
        offset: int = 0,
        sort: str | None = None,
        direction: str | None = None,
        phrase: str | None = None,
        **filters: Any,
    ) -> list[Backup]:
        """
        List backups.

        Args:
            max_results: Maximum number of results
            offset: Pagination offset
            phrase: Search phrase
            **filters: Additional filters

        Returns:
            List of backups
        """
        return super().list(
            max_results=max_results,
            offset=offset,
            sort=sort,
            direction=direction,
            phrase=phrase,
            **filters,
        )

    def get(self, backup_id: int) -> Backup:
        """
        Get a backup by ID.

        Args:
            backup_id: Backup ID

        Returns:
            Backup object
        """
        return super().get(backup_id)

    def delete(self, backup_id: int) -> bool:
        """
        Delete a backup configuration.

        Args:
            backup_id: Backup ID

        Returns:
            True if deleted
        """
        return self._delete(backup_id)

    def execute(self, backup_id: int) -> dict[str, Any]:
        """
        Trigger an immediate backup execution.

        Args:
            backup_id: Backup ID

        Returns:
            Execution status response
        """
        path = f"{self._path}/{backup_id}/execute"
        return self._http.post(path)

    def list_results(
        self,
        backup_id: int,
        max_results: int | None = None,
    ) -> List[BackupResult]:
        """
        List execution results for a backup.

        Args:
            backup_id: Backup ID
            max_results: Maximum number of results

        Returns:
            List of backup results
        """
        path = f"{self._path}/{backup_id}/results"
        params: dict[str, Any] = {}
        if max_results is not None:
            params["max"] = max_results
        response = self._http.get(path, params=params or None)
        return [BackupResult.model_validate(r) for r in response.get("results", [])]

    def list_jobs(
        self,
        max_results: int | None = None,
        offset: int = 0,
    ) -> List[BackupJob]:
        """
        List backup jobs (schedules).

        Args:
            max_results: Maximum number of results
            offset: Pagination offset

        Returns:
            List of backup jobs
        """
        params: dict[str, Any] = {}
        if max_results is not None:
            params["max"] = max_results
        if offset:
            params["offset"] = offset
        response = self._http.get("/backups/jobs", params=params or None)
        return [BackupJob.model_validate(j) for j in response.get("jobs", [])]

    def get_job(self, job_id: int) -> BackupJob:
        """
        Get a backup job by ID.

        Args:
            job_id: Backup job ID

        Returns:
            Backup job
        """
        response = self._http.get(f"/backups/jobs/{job_id}")
        job = BackupJob.model_validate(response.get("job", response))
        if job.id != job_id:
            raise MTNCloudError("Unexpected backup job ID")
        return job

    def execute_job(self, job_id: int) -> dict[str, Any]:
        """
        Execute a backup job immediately.

        Args:
            job_id: Backup job ID

        Returns:
            Execution status response
        """
        return self._http.post(f"/backups/jobs/{job_id}/execute")

    def _save_job(
        self,
        job_id: int | None,
        name: str,
        code: str,
        retention_count: int,
        schedule_id: int | None,
    ) -> BackupJob:
        if (
            not name.strip()
            or not code.strip()
            or retention_count < 1
            or schedule_id is not None
            and schedule_id < 1
        ):
            raise ValueError(
                "Specify name, code, retention count and an optional positive schedule ID"
            )
        body = {
            "job": {
                "name": name,
                "code": code,
                "retentionCount": retention_count,
                "scheduleId": schedule_id,
            }
        }
        if job_id is None:
            row = self._http.post("/backups/jobs", json=body).get("job", {})
            if row.get("code") != code or not row.get("id"):
                raise MTNCloudError("Creation unconfirmed. Check jobs by code before retrying.")
            job_id = positive_id(row["id"])
        else:
            if self.get_job(positive_id(job_id)).code != code:
                raise ResourceConflictError("Unexpected job code")
            self._http.put(f"/backups/jobs/{job_id}", json=body)
        got = self.get_job(job_id)
        if (got.name, got.code, got.retention_count, (got.schedule or {}).get("id")) != (
            name,
            code,
            retention_count,
            schedule_id,
        ):
            raise MTNCloudError(f"Check settings for backup job {job_id} before retrying")
        return got

    def create_job(
        self, name: str, *, code: str, retention_count: int, schedule_id: int | None = None
    ) -> BackupJob:
        """Create a job. MTN manages backup source assignment separately."""
        return self._save_job(None, name, code, retention_count, schedule_id)

    def update_job(
        self, job_id: int, *, name: str, code: str, retention_count: int, schedule_id: int | None
    ) -> BackupJob:
        """Replace job settings. Pass None to remove a schedule."""
        return self._save_job(job_id, name, code, retention_count, schedule_id)

    def delete_job(self, job_id: int, *, code: str) -> bool:
        job = self.get_job(positive_id(job_id))
        if job.code != code or job.backups != []:
            raise ResourceConflictError(
                "Verify job code and remove assigned backups before deletion"
            )
        self._http.delete(f"/backups/jobs/{job_id}")
        try:
            self.get_job(job_id)
        except NotFoundError:
            return True
        raise MTNCloudError("Job deletion not confirmed")

    def all_jobs(self, *, exact_name: str | None = None) -> List[BackupJob]:
        """Read backup schedules across all pages, optionally by literal name."""
        return list(_Jobs(self._http).iter_all(exact_name=exact_name))

    def list_types(self, *, exact_name: str | None = None) -> List[BackupType]:
        return list(_BackupTypes(self._http).iter_all(exact_name=exact_name))

    def list_restores(self, *, exact_name: str | None = None) -> List[BackupRestore]:
        return list(_Restores(self._http).iter_all(exact_name=exact_name))

    def all_results(self, *, exact_name: str | None = None) -> List[BackupResult]:
        """Read results across all visible backups."""
        return list(_Results(self._http).iter_all(exact_name=exact_name))


class _Jobs(BaseResource[BackupJob]):
    _model = BackupJob
    _path, _list_key = "/backups/jobs", "jobs"


class _Restores(BaseResource[BackupRestore]):
    _model = BackupRestore
    _path, _list_key = "/backups/restores", "restores"


class _BackupTypes(BaseResource[BackupType]):
    _model = BackupType
    _path, _list_key = "/backups/types", "backupTypes"


class _Results(BaseResource[BackupResult]):
    _model = BackupResult
    _path, _list_key = "/backups/results", "results"
