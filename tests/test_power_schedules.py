import pytest

from mtn_cloud.exceptions import MTNCloudError, NotFoundError, ResourceConflictError
from mtn_cloud.models.power_schedule import PowerScheduleSettings


def test_schedule_round_trip_and_readback(sdk, mock_http):
    settings = PowerScheduleSettings(
        name="ops", timezone="UTC", hours={"monday": "08:30-17:30", "sunday": "00:00-00:00"}
    )
    row = settings.to_api_payload()["schedule"]
    assert (row["mondayOn"], row["mondayOnTime"], row["tuesdayOffTime"]) == (8, "08:30", "24:00")
    saved = {"schedule": dict(row, id=1)}
    mock_http.post.return_value = saved
    mock_http.get.side_effect = [
        saved,
        saved,
        {"schedule": dict(row, id=1, scheduleType="power off")},
        NotFoundError("gone"),
    ]
    schedules = sdk.power_schedules
    assert schedules.create(settings).hours == settings.hours
    updated = settings.model_copy(update={"stop_only": True})
    with pytest.raises(MTNCloudError, match="retrying"):
        schedules.update(1, updated)
    assert schedules.update(1, updated).stop_only
    assert schedules.delete(1)


def test_assignment_requires_expected_schedule(sdk, mock_http):
    current = {"instance": {"id": 2, "powerSchedule": {"type": {"id": 1}}}}
    empty = {"instance": {"id": 2, "powerSchedule": None}}
    mock_http.get.side_effect = [current, current, empty, empty, {}]
    schedules = sdk.power_schedules
    with pytest.raises(ResourceConflictError):
        schedules.assign(2, None)
    assert schedules.assign(2, None, expected=1)
    assert not schedules.assign(2, None)
    mock_http.put.assert_called_once_with(
        "/instances/2", json={"instance": {"powerScheduleType": None}}
    )
    with pytest.raises(MTNCloudError, match="Missing"):
        schedules.assignment(2)


@pytest.mark.parametrize("hours", ["25:00-26:00", "22:00-01:00"])
def test_invalid_weekly_window(hours):
    with pytest.raises(ValueError):
        PowerScheduleSettings(name="vm", timezone="UTC", hours={"monday": hours})
