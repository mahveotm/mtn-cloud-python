from unittest.mock import patch

import pytest

from mtn_cloud.exceptions import MTNCloudError, NotFoundError


@pytest.fixture
def peering(sdk, mock_http):
    members = set()

    def read(path, **kwargs):
        if path == "/networks":
            return {"networks": [{"id": i, "labels": ["pcx-group:ops"]} for i in sorted(members)]}
        if path == "/networks/routers":
            return {
                "networkRouters": [
                    {"id": i, "interfaces": [{"network": {"id": i}}]} for i in sorted(members)
                ]
            }
        assert path == "/catalog/items/7"
        return {"item": {"id": 7, "execution": {"status": "complete"}}}

    mock_http.get.side_effect = read

    def submit(code, config):
        assert code == "pcx-peer"
        action = config["pcxAction"]
        if action == "delete":
            members.clear()
        elif action == "remove":
            members.difference_update(config["pcxRouters"])
        else:
            members.update(config["pcxRouters"])
        return 7

    with patch(
        "mtn_cloud.resources.catalog.CatalogOrderResource._submit_workflow", side_effect=submit
    ) as orders:
        yield sdk.network_peerings, orders


def test_hub_first_and_bounded_membership_changes(peering):
    peers, orders = peering
    initial = list(range(1, 30))
    assert peers.create("ops", router_ids=initial, hub_router_id=29).router_ids == initial
    create, extend = [c.args[1] for c in orders.call_args_list]
    assert create["pcxHub"] == "29" and create["pcxRouters"] == [29, *range(1, 20)]
    assert extend["pcxAction"] == "add"
    peers.update("ops", router_ids=list(range(2, 31)))
    assert [c.args[1]["pcxAction"] for c in orders.call_args_list[-2:]] == ["remove", "add"]
    assert peers.delete("ops")
    with pytest.raises(NotFoundError):
        peers.get("ops")


def test_peering_reconciliation_after_unconfirmed_order(peering, mock_http):
    peers, orders = peering
    with pytest.raises(ValueError, match="hub"):
        peers.create("ops", router_ids=[1, 2], hub_router_id=3)
    with pytest.raises(ValueError, match="distinct"):
        peers.create("ops", router_ids=[1, 1])
    mock_http.get.side_effect = [{"networks": []}, MTNCloudError("unknown")]
    with pytest.raises(MTNCloudError) as exc:
        peers.create("ops", router_ids=[2, 1])
    assert exc.value.response == {"name": "ops", "order_id": 7, "router_ids": [1, 2]}
    orders.assert_called_once()
