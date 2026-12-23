"""Identity metadata and secret write boundaries."""

import pytest

from mtn_cloud.exceptions import MTNCloudError, NotFoundError


def test_user_roles_and_explicit_access(managed_api, mock_http):
    users = managed_api.users
    user = users.create(
        "ops",
        email="ops@example.org",
        password="private",
        role_ids=[3],
        receive_notifications=False,
    )
    assert "private" not in user.model_dump_json()
    assert mock_http.post.call_args.kwargs["json"]["user"]["roles"] == [{"id": 3}]
    users.update(1, username="ops", role_ids=[], password_expired=True)
    assert mock_http.put.call_args.kwargs["json"]["user"] == {
        "username": "ops",
        "roles": [],
        "passwordExpired": True,
    }
    row = {"id": 1, "username": "ops"}
    mock_http.get.side_effect = [{"users": [row]}, {"user": row}, {"user": row}]
    assert users.get_by_name("ops").id == users.get(1).id == users.get(1, include_access=True).id
    mock_http.get.assert_called_with("/users/1", params={"includeAccess": "true"}, sensitive=True)


def test_group_membership_omitted_vs_cleared(managed_api, mock_http):
    groups = managed_api.user_groups
    assert groups.create("ops", user_ids=[3]).user_ids == [3]
    groups.update(1, sudo_access=False)
    assert mock_http.put.call_args.kwargs["json"] == {"userGroup": {"sudoUser": False}}
    assert groups.update(1, user_ids=[]).user_ids == []


def test_role_ownership_is_not_a_permission(managed_api, mock_http):
    roles = managed_api.roles
    with pytest.raises(ValueError, match="ownership"):
        roles.create("ops", permission_set={"accountId": 7})
    assert roles.create("ops").authority == "ops"
    roles.update(1, permission_set={"features": []})
    assert mock_http.put.call_args.kwargs["json"] == {"role": {"features": []}}
    mock_http.get.return_value = {"roles": [{"id": 1, "authority": "ops"}]}
    assert roles.get_by_name("ops").id == 1


def test_key_pair_metadata_excludes_private_fields(managed_api, mock_http):
    keys = managed_api.key_pairs
    with pytest.raises(ValueError, match="passphrase"):
        keys.create("ops", public_key="key", passphrase="private")
    saved = keys.create(
        "ops", public_key="key", private_key="test-sensitive", passphrase="test-sensitive"
    )
    assert saved.public_key == "key" and "test-sensitive" not in saved.model_dump_json()
    assert mock_http.post.call_args.kwargs["sensitive"]


def test_credential_rotation_requires_current_type(sdk, mock_http):
    creds = sdk.credentials
    row = {"credential": {"id": 1, "name": "ops", "type": {"code": "tenant-username-keypair"}}}
    mock_http.get.side_effect = [row, row, {"credential": {"id": 1}}]
    mock_http.put.return_value = row
    with pytest.raises(ValueError, match="exactly"):
        creds.update(1, password="bad")
    creds.update(1, tenant="tenant", username="ops", key_pair_id=2)
    body = mock_http.put.call_args.kwargs["json"]["credential"]
    assert body["authPath"] == "tenant" and body["keyPair"] == {"id": 2}
    with pytest.raises(MTNCloudError, match="confirm"):
        creds.update(1, api_key="key")
    mock_http.put.assert_called_once()


def test_cypher_checks_returned_identity_and_ttl(sdk, mock_http):
    cypher = sdk.cypher
    item = {"id": 1, "itemKey": "secret/team/app"}
    mock_http.post.return_value = {"cypher": item}
    mock_http.get.side_effect = [
        {"cyphers": [item]},
        {"cyphers": []},
        {"cypher": item},
        {"cypher": item, "data": "value"},
    ]
    with pytest.raises(ValueError, match="ttl"):
        cypher.create("team/app", value="private", ttl=-1)
    entry = cypher.create("team/app", value="private", ttl=0)
    assert mock_http.post.call_args.kwargs["params"]["ttl"] == 0
    assert cypher.inventory.get(1).item_key == entry.item_key
    with pytest.raises(NotFoundError):
        cypher.inventory.get(2)
    with pytest.raises(MTNCloudError, match="nonempty"):
        cypher.get("team/app")
    with pytest.raises(MTNCloudError, match="confirm"):
        cypher.get("wrong")
    assert cypher.delete("team/app")
    mock_http.delete.assert_called_once_with("/cypher/secret/team/app", sensitive=True)
