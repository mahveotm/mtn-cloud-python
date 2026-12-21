"""Power schedule CRUD and verified VM assignments."""

from threading import Lock

from mtn_cloud.exceptions import MTNCloudError, ResourceConflictError
from mtn_cloud.http import HTTPClient
from mtn_cloud.models.power_schedule import PowerSchedule, PowerScheduleSettings
from mtn_cloud.resources._managed import positive_id
from mtn_cloud.resources.base import BaseResource


class PowerSchedulesResource(BaseResource[PowerSchedule]):
    _path, _list_key, _item_key = "/power-schedules", "schedules", "schedule"
    _name, _model = "power schedule", PowerSchedule

    def __init__(self, http: HTTPClient) -> None:
        super().__init__(http)
        self._lock = Lock()

    def get(self, resource_id: int) -> PowerSchedule:
        schedule = super().get(positive_id(resource_id))
        if schedule.id != resource_id:
            raise MTNCloudError("Unexpected schedule ID")
        return schedule

    def _verify(self, schedule_id: int, settings: PowerScheduleSettings) -> PowerSchedule:
        current = self.get(schedule_id)
        if any(
            (getattr(current, k) if k != "description" else current.description or "") != value
            for k, value in settings.model_dump().items()
        ):
            raise MTNCloudError(f"Check power schedule {schedule_id} before retrying")
        return current

    def create(self, settings: PowerScheduleSettings) -> PowerSchedule:
        response = self._http.post(self._path, json=settings.to_api_payload())
        return self._verify(response.get("schedule", {}).get("id"), settings)

    def update(self, schedule_id: int, settings: PowerScheduleSettings) -> PowerSchedule:
        """Replace all settings. Omitted weekdays reset to all day."""
        self._http.put(f"{self._path}/{positive_id(schedule_id)}", json=settings.to_api_payload())
        return self._verify(schedule_id, settings)

    def delete(self, schedule_id: int) -> bool:
        self._delete(positive_id(schedule_id))
        if self.exists(schedule_id):
            raise MTNCloudError("Schedule deletion unconfirmed")
        return True

    def assignment(self, instance_id: int) -> int | None:
        row = self._http.get(f"/instances/{positive_id(instance_id)}", sensitive=True).get(
            "instance", {}
        )
        if row.get("id") != instance_id or "powerSchedule" not in row:
            raise MTNCloudError("Missing power schedule evidence")
        schedule = row["powerSchedule"]
        return None if schedule is None else positive_id(schedule.get("type", {}).get("id"))

    def assign(
        self, instance_id: int, schedule_id: int | None, *, expected: int | None = None
    ) -> bool:
        """Set or remove one assignment only if the existing schedule is the expected one."""
        with self._lock:
            if schedule_id is not None:
                self.get(schedule_id)
            current = self.assignment(instance_id)
            if current == schedule_id:
                return False
            if current != expected:
                raise ResourceConflictError(f"Unexpected current power schedule {current}")
            self._http.put(
                f"/instances/{instance_id}", json={"instance": {"powerScheduleType": schedule_id}}
            )
            if self.assignment(instance_id) != schedule_id:
                raise MTNCloudError("Assignment unconfirmed. Check the VM before retrying.")
            return True
