"""Protect a replacement health monitor when deleting by pool ID."""

import json
from unittest.mock import MagicMock

from mtn_cloud.resources.load_balancers import LoadBalancersResource


def test_monitor_delete_does_not_remove_replacement(mock_http: MagicMock) -> None:
    task = {
        "id": 1,
        "code": "lboperate.terraform",
        "visibility": "public",
        "taskType": {"code": "octaviaLbOperations"},
    }
    lb = {
        "id": "lb",
        "provisioning_status": "ACTIVE",
        "pools": [{"id": "pool", "healthmonitor": {"id": "replacement"}}],
    }
    output = json.dumps({"success": True, "action": "read", "result": {"loadbalancer": lb}})
    event = {"processType": {"code": "executeTask"}, "output": output}
    job = {"id": 7, "status": "complete", "process": {"events": [event]}}
    mock_http.post.return_value = {"jobExecution": {"id": 7}}
    mock_http.get.side_effect = [{"tasks": [task]}, {"jobExecution": job}]

    assert LoadBalancersResource(mock_http).delete_health_monitor(4, "lb", "pool", "old")
    mock_http.post.assert_called_once()
    assert mock_http.post.call_args.kwargs["json"]["job"]["customOptions"] == {
        "action": "read",
        "networkId": "4",
        "lbId": "lb",
    }
