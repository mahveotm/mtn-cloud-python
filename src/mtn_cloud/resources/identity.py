"""Manage tenant identities and write-only credentials."""

from __future__ import annotations

from typing import Any, Literal
from urllib.parse import quote

from pydantic import SecretStr, ValidationError
from typing_extensions import TypedDict, Unpack

from mtn_cloud.exceptions import MTNCloudError, NotFoundError
from mtn_cloud.http import HTTPClient
from mtn_cloud.models.identity import Credential, CypherEntry, CypherSecret, KeyPair, UserGroup
from mtn_cloud.models.user import User, UserRole
from mtn_cloud.resources._managed import ManagedResource, fields, positive_id, references, secret
from mtn_cloud.resources.base import BaseResource


class UsersResource(ManagedResource[User]):
    """Manage users and assigned roles in the current account."""

    _path, _item_key, _list_key = "/users", "user", "users"
    _model, _name = User, "user"
    _lookup_name_field = "username"
    _sensitive = True

    def get(self, resource_id: int, *, include_access: bool = False) -> User:
        """Optionally request effective permissions, which may require additional access."""
        if not include_access:
            return super().get(resource_id)
        data = self._http.get(
            f"/users/{positive_id(resource_id)}", params={"includeAccess": "true"}, sensitive=True
        )
        return self._check_id(self._parse_item(data), resource_id)

    def get_by_name(self, name: str) -> User:
        """Find a user by exact username, not display name."""
        return self._get_exact(name, field=self._lookup_name_field)

    def create(
        self,
        username: str,
        *,
        email: str,
        role_ids: list[int],
        password: str | SecretStr,
        first_name: str | None = None,
        last_name: str | None = None,
        password_expired: bool | None = None,
        receive_notifications: bool | None = None,
        linux_username: str | None = None,
        linux_password: str | SecretStr | None = None,
        linux_key_pair_id: int | None = None,
        windows_username: str | None = None,
        windows_password: str | SecretStr | None = None,
    ) -> User:
        self._http.require_verified_https()
        return self._add(
            fields(
                username=username,
                email=email,
                roles=references(role_ids),
                password=secret(password),
                firstName=first_name,
                lastName=last_name,
                passwordExpired=password_expired,
                receiveNotifications=receive_notifications,
                linuxUsername=linux_username,
                linuxPassword=secret(linux_password) if linux_password is not None else None,
                linuxKeyPairId=positive_id(linux_key_pair_id)
                if linux_key_pair_id is not None
                else None,
                windowsUsername=windows_username,
                windowsPassword=secret(windows_password) if windows_password is not None else None,
            )
        )

    def update(
        self,
        user_id: int,
        *,
        username: str | None = None,
        email: str | None = None,
        role_ids: list[int] | None = None,
        password: str | SecretStr | None = None,
        first_name: str | None = None,
        last_name: str | None = None,
        password_expired: bool | None = None,
        receive_notifications: bool | None = None,
        linux_username: str | None = None,
        linux_password: str | SecretStr | None = None,
        linux_key_pair_id: int | None = None,
        windows_username: str | None = None,
        windows_password: str | SecretStr | None = None,
    ) -> User:
        """Change supplied fields. Passing role_ids replaces all assignments."""
        self._http.require_verified_https()
        return self._change(
            user_id,
            fields(
                username=username,
                email=email,
                roles=references(role_ids),
                password=secret(password) if password is not None else None,
                firstName=first_name,
                lastName=last_name,
                passwordExpired=password_expired,
                receiveNotifications=receive_notifications,
                linuxUsername=linux_username,
                linuxPassword=secret(linux_password) if linux_password is not None else None,
                linuxKeyPairId=positive_id(linux_key_pair_id)
                if linux_key_pair_id is not None
                else None,
                windowsUsername=windows_username,
                windowsPassword=secret(windows_password) if windows_password is not None else None,
            ),
        )


class UserGroupsResource(ManagedResource[UserGroup]):
    """User membership and OS login settings, distinct from cloud inventory groups."""

    _path, _item_key, _list_key = "/user-groups", "userGroup", "userGroups"
    _model, _name = UserGroup, "user group"
    _sensitive = True

    def create(
        self,
        name: str,
        *,
        user_ids: list[int] | None = None,
        description: str | None = None,
        sudo_access: bool = False,
        server_group: str | None = None,
    ) -> UserGroup:
        return self._add(
            fields(
                name=name,
                users=references(user_ids or []),
                description=description,
                sudoUser=sudo_access,
                serverGroup=server_group,
            )
        )

    def update(
        self,
        user_group_id: int,
        *,
        name: str | None = None,
        user_ids: list[int] | None = None,
        description: str | None = None,
        sudo_access: bool | None = None,
        server_group: str | None = None,
    ) -> UserGroup:
        """Supply user_ids=[] to remove all members."""
        return self._change(
            user_group_id,
            fields(
                name=name,
                users=references(user_ids),
                description=description,
                sudoUser=sudo_access,
                serverGroup=server_group,
            ),
        )


def _permissions(permission_set: dict[str, Any] | None) -> dict[str, Any]:
    if not permission_set:
        return {}
    if permission_set.keys() & {
        "id",
        "authority",
        "name",
        "description",
        "account",
        "accountId",
        "roleType",
        "multitenant",
        "multitenantLocked",
    }:
        raise ValueError("permission_set cannot override role metadata or ownership.")
    return permission_set


class RolesResource(ManagedResource[UserRole]):
    """Manage roles. Permission sets use MTN's native permission field names."""

    _path, _item_key, _list_key = "/roles", "role", "roles"
    _model, _name = UserRole, "role"
    _lookup_name_field = "authority"

    def get_by_name(self, name: str) -> UserRole:
        return self._get_exact(name, field=self._lookup_name_field)

    def create(
        self,
        name: str,
        *,
        description: str | None = None,
        role_type: Literal["user", "account"] = "user",
        multitenant: bool | None = None,
        multitenant_locked: bool | None = None,
        permission_set: dict[str, Any] | None = None,
    ) -> UserRole:
        if role_type not in {"user", "account"}:
            raise ValueError("role_type must be user or account.")
        return self._add(
            fields(
                authority=name,
                description=description,
                roleType=role_type,
                multitenant=multitenant,
                multitenantLocked=multitenant_locked,
            )
            | _permissions(permission_set)
        )

    def update(
        self,
        role_id: int,
        *,
        name: str | None = None,
        description: str | None = None,
        multitenant: bool | None = None,
        multitenant_locked: bool | None = None,
        permission_set: dict[str, Any] | None = None,
    ) -> UserRole:
        return self._change(
            role_id,
            fields(
                authority=name,
                description=description,
                multitenant=multitenant,
                multitenantLocked=multitenant_locked,
            )
            | _permissions(permission_set),
        )


class KeyPairsResource(ManagedResource[KeyPair]):
    """SSH key pairs are immutable. Import new material as a separate key pair."""

    _path, _item_key, _list_key = "/key-pairs", "keyPair", "keyPairs"
    _model, _name = KeyPair, "key pair"
    _sensitive = True

    def create(
        self,
        name: str,
        *,
        public_key: str,
        private_key: str | SecretStr | None = None,
        passphrase: str | SecretStr | None = None,
    ) -> KeyPair:
        if not public_key.strip():
            raise ValueError("public_key cannot be blank.")
        if private_key is None and passphrase is not None:
            raise ValueError("passphrase requires a private key.")
        if private_key is not None:
            self._http.require_verified_https()
        return self._add(
            fields(
                name=name,
                publicKey=public_key,
                privateKey=secret(private_key) if private_key is not None else None,
                passphrase=secret(passphrase) if passphrase is not None else None,
            )
        )


class CredentialFields(TypedDict, total=False):
    """The fields for one type of stored credential. Secrets accept SecretStr directly."""

    access_key: str | SecretStr
    secret_key: str | SecretStr
    username: str
    password: str | SecretStr
    client_id: str
    client_secret: str | SecretStr
    email: str
    api_key: str | SecretStr
    tenant: str
    key_pair_id: int


_CREDENTIAL_FIELDS = {
    "access-key-secret": {"access_key", "secret_key"},
    "api-key": {"api_key"},
    "client-id-secret": {"client_id", "client_secret"},
    "email-private-key": {"email", "key_pair_id"},
    "tenant-username-keypair": {"tenant", "username", "key_pair_id"},
    "username-password": {"username", "password"},
    "username-api-key": {"username", "api_key"},
    "username-keypair": {"username", "key_pair_id"},
    "username-password-keypair": {"username", "password", "key_pair_id"},
}


def _credential_body(
    name: str, kind: str, description: str | None, enabled: bool | None, values: CredentialFields
) -> dict[str, Any]:
    required = _CREDENTIAL_FIELDS.get(kind)
    if required is None:
        raise ValueError("Unknown credential type.")
    if values.keys() != required:
        raise ValueError(f"{kind} requires exactly these fields: {', '.join(sorted(required))}.")
    body = fields(name=name, type=kind, description=description, enabled=enabled)
    for key, value in values.items():
        if key == "key_pair_id":
            body["keyPair"] = {"id": positive_id(values["key_pair_id"])}
            continue
        if not isinstance(value, str | SecretStr):
            raise ValueError(f"Expected a string for {key}.")
        if key in {"password", "secret_key", "api_key", "client_secret"}:
            body["password"] = secret(value)
        elif key == "tenant":
            body["authPath"] = secret(value)
        else:
            body["username"] = secret(value)
    return body


class CredentialsResource(ManagedResource[Credential]):
    """Manage credential metadata and rotate complete credential material."""

    _path, _item_key, _list_key = "/credentials", "credential", "credentials"
    _model, _name = Credential, "credential"
    _sensitive = True

    def create(
        self,
        name: str,
        *,
        credential_type: str,
        description: str | None = None,
        enabled: bool = True,
        **values: Unpack[CredentialFields],
    ) -> Credential:
        self._http.require_verified_https()
        return self._add(_credential_body(name, credential_type, description, enabled, values))

    def update(
        self,
        credential_id: int,
        *,
        name: str | None = None,
        description: str | None = None,
        enabled: bool | None = None,
        **values: Unpack[CredentialFields],
    ) -> Credential:
        """Read immutable type before rotating. MTN may clear a secret omitted from PUT."""
        self._http.require_verified_https()
        current = self.get(credential_id)
        if not current.type or (name is None and not current.name):
            raise MTNCloudError("Cannot confirm credential name and type.")
        return self._change(
            credential_id,
            _credential_body(
                name if name is not None else current.name or "",
                current.type.code,
                description,
                enabled,
                values,
            ),
        )


class CypherInventory(BaseResource[CypherEntry]):
    """List metadata without requesting user-supplied mount paths."""

    _path, _item_key, _list_key = "/cypher", "cypher", "cyphers"
    _model, _name = CypherEntry, "Cypher entry"
    _sensitive = True

    def _parse_list(self, data: dict[str, Any]) -> list[CypherEntry]:
        try:
            return super()._parse_list(data)
        except ValidationError:
            raise MTNCloudError("Invalid Cypher inventory.") from None

    def get(self, resource_id: int) -> CypherEntry:
        """Find metadata by ID without decrypting or generating a value."""
        positive_id(resource_id)
        for entry in self.iter_all():
            if entry.id == resource_id:
                return entry
        raise NotFoundError(resource_type="Cypher entry", resource_id=resource_id)


def _secret_path(key: str) -> str:
    if any(
        part in {"", ".", ".."}
        or part != part.strip()
        or not part.isprintable()
        or any(c in part for c in "\\%?#")
        for part in key.split("/")
    ):
        raise ValueError("Use a relative Cypher key with no encoded, empty or traversal segments.")
    return "/cypher/secret/" + quote(key, safe="/")


class CypherResource:
    """Read and write string values under the secret mount only."""

    def __init__(self, http: HTTPClient) -> None:
        self._http = http
        self.inventory = CypherInventory(http)

    def _entry(self, key: str, data: dict[str, Any]) -> CypherEntry:
        item = data.get("cypher")
        if (
            not isinstance(item, dict)
            or item.get("itemKey") != f"secret/{key}"
            or type(item.get("id")) is not int
            or item["id"] < 1
        ):
            raise MTNCloudError("Unable to confirm returned Cypher key.")
        try:
            return CypherEntry.model_validate(
                {**item, "lease_duration": data.get("lease_duration")}
            )
        except ValidationError:
            raise MTNCloudError("Invalid Cypher metadata.") from None

    def create(self, key: str, *, value: str | SecretStr, ttl: int | None = None) -> CypherEntry:
        """Write a string, potentially replacing a value at the same path. TTL is in seconds."""
        path = _secret_path(key)
        if ttl is not None and (type(ttl) is not int or ttl < 0):
            raise ValueError("ttl must be a nonnegative number of seconds.")
        self._http.require_verified_https()
        data = self._http.post(
            path,
            params=fields(type="string", ttl=ttl),
            json={"value": secret(value)},
            sensitive=True,
        )
        return self._entry(key, data)

    def get(self, key: str) -> CypherSecret:
        """Explicitly decrypt a string. The value is excluded from model_dump()."""
        path = _secret_path(key)
        self._http.require_verified_https()
        data = self._http.get(path, sensitive=True)
        entry = self._entry(key, data)
        value = data.get("data")
        if not isinstance(value, str) or not value:
            raise MTNCloudError("Cypher response did not include a nonempty string secret.")
        return CypherSecret(**entry.model_dump(), value=SecretStr(value))

    def delete(self, key: str) -> bool:
        """Submit deletion of a secret at the specified relative key."""
        path = _secret_path(key)
        self._http.require_verified_https()
        self._http.delete(path, sensitive=True)
        return True
