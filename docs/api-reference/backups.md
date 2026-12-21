# Resource: `cloud.backups` (`BackupsResource`)

### `list(max_results=None, offset=0, phrase=None, **filters) -> list[Backup]`

- Endpoint: `GET /api/backups`
- Parameters:
    - Shared list args (see [API Reference](./index.md#shared-list-query-arguments))
- Returns: `list[Backup]`
- Raises: common API exceptions

### `get(backup_id: int) -> Backup`

- Endpoint: `GET /api/backups/{backup_id}`
- Returns: `Backup`
- Raises: common API exceptions

### `execute(backup_id: int) -> dict[str, Any]`

- Endpoint: `POST /api/backups/{backup_id}/execute`
- Triggers an immediate out-of-schedule backup run
- Returns: raw execution status response
- Raises: common API exceptions

### `list_results(backup_id: int, max_results=None) -> list[BackupResult]`

- Endpoint: `GET /api/backups/{backup_id}/results`
- Parameters:
    - `max_results`: maps to query `max`
- Returns: `list[BackupResult]` — each result carries `status`, `size_in_mb`, `duration_millis`, `start_date`, `end_date`
- Raises: common API exceptions

### `delete(backup_id: int) -> bool`

- Endpoint: `DELETE /api/backups/{backup_id}`
- Returns: `True` on success
- Raises: common API exceptions

---

## Job management

### `list_jobs(max_results=None, offset=0) -> list[BackupJob]`

- Endpoint: `GET /api/backups/jobs`
- Returns: `list[BackupJob]`
- Raises: common API exceptions

### `get_job(job_id: int) -> BackupJob`

- Endpoint: `GET /api/backups/jobs/{job_id}`
- Returns: `BackupJob`
- Raises: common API exceptions

### `execute_job(job_id: int) -> dict[str, Any]`

- Endpoint: `POST /api/backups/jobs/{job_id}/execute`
- Triggers an immediate run of all backups under the job
- Returns: raw execution status response
- Raises: common API exceptions

## Schedule and inspect backup jobs

```python
job = cloud.backups.create_job(
    "daily-reports", code="daily-reports", retention_count=7,
    schedule_id=schedule_id,
)
print(job.id, job.backup_ids)
```

Assign backup sources separately in the console. An empty `backup_ids` means no assigned sources. A value of `None` means MTN omitted the assignments. Check job details after assigning a source.

- `update_job(job.id, name=..., code=job.code, retention_count=..., schedule_id=...)` verifies the code and replaces the settings. Pass `schedule_id=None` to clear the schedule.
- `delete_job(job.id, code=job.code)` requires confirmed empty assignments and checks that the job disappeared.
- `list_types()`, `all_results()` and `list_restores()` read the corresponding inventories across pages.

See [recovery readiness](recovery.md) for signed restore evidence and VM deletion protection.

## Inventory across pages

Use `backups.all_jobs()`, `backups.list_types()`, `backups.list_restores()` and `backups.all_results()` to read complete collections. They accept `exact_name`, as do `backups.iter_all()`, `instances.list_snapshots(instance_id)` and `instances.list_floating_ips()`. Names are case-sensitive. A job's `backup_ids` is `None` when MTN omits assignment information. An empty list means the job protects no sources.
