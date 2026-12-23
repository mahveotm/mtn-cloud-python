import pytest

from mtn_cloud.exceptions import MTNCloudError, NotFoundError


def test_budget_scope_and_quarterly_amounts(managed_api, mock_http):
    budgets = managed_api.budgets
    budgets.create(
        "ops", scope="group", scope_id=2, interval="quarter", costs=[0, 1, 2, 3], year=2027
    )
    row = mock_http.post.call_args.kwargs["json"]["budget"]
    assert row["scopeGroupId"] == 2 and row["year"] == "2027"
    budgets.update(1, enabled=False)
    assert mock_http.put.call_args.kwargs["json"] == {"budget": {"enabled": False}}
    with pytest.raises(ValueError, match="scope_id"):
        budgets.update(1, scope="cloud")
    with pytest.raises(ValueError, match="monthly"):
        budgets.update(1, interval="month", costs=[1])
    with pytest.raises(ValueError, match="finite"):
        budgets.update(1, interval="year", costs=[float("inf")])
    mock_http.put.assert_called_once()


def test_scaling_bounds(managed_api, mock_http):
    scales = managed_api.scale_thresholds
    scales.create("cpu", min_cpu=20, max_cpu=80, scale_increment=1)
    row = mock_http.post.call_args.kwargs["json"]["scaleThreshold"]
    assert row["autoUp"] is False and row["maxCpu"] == 80
    scales.update(1, min_count=2)
    with pytest.raises(ValueError, match="exceed"):
        scales.update(1, min_cpu=90, max_cpu=70)
    with pytest.raises(ValueError, match="Invalid"):
        scales.update(1, max_disk=101)
    with pytest.raises(ValueError, match="positive"):
        scales.update(1, scale_increment=0)
    mock_http.put.assert_called_once()


def test_wiki_empty_response_and_newline(managed_api, mock_http):
    wiki = managed_api.wiki_pages
    mock_http.get.return_value = {"page": {}}
    assert wiki.list() == []
    with pytest.raises(NotFoundError):
        wiki.get(1)
    wiki.create("notes", content="hello\n")
    assert mock_http.post.call_args.kwargs["json"]["page"]["content"] == "hello"
    wiki.update(1, content="")
    assert mock_http.put.call_args.kwargs["json"] == {"page": {"content": ""}}
    mock_http.get.return_value = {"page": {"id": 2}}
    with pytest.raises(MTNCloudError, match="Unexpected"):
        wiki.get(1)


def test_environment_write_checks(managed_api, mock_http):
    env = managed_api.environments
    with pytest.raises(ValueError, match="visibility"):
        env.create("dev", visibility="unknown")
    with pytest.raises(ValueError, match="blank"):
        env.create(" ")
    with pytest.raises(ValueError, match="Specify"):
        env.update(1)
    with pytest.raises(ValueError, match="positive"):
        env.delete(0)
    env.update(1, active=False)
    assert mock_http.put.call_args.kwargs["json"] == {"environment": {"active": False}}
    assert env.delete(1)
    mock_http.get.side_effect = [
        {"environments": [{"id": 1, "name": "dev"}]},
        {"environment": {"id": 0}},
        {"environments": [{}]},
    ]
    assert env.get_by_name("dev").id == 1
    with pytest.raises(MTNCloudError, match="ID"):
        env.get(1)
    with pytest.raises(MTNCloudError, match="list"):
        env.list()
