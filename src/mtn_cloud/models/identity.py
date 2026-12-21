"""Identity metadata and explicitly requested Cypher values."""

from pydantic import Field, SecretStr

from mtn_cloud.models.base import BaseModel, Resource


class UserGroup(Resource):
    """A user group with optional server login settings."""

    description: str | None = None
    sudo_access: bool | None = Field(default=None, alias="sudoUser")
    server_group: str | None = Field(default=None, alias="serverGroup")
    users: list[Resource] | None = None

    @property
    def user_ids(self) -> list[int] | None:
        return [user.id for user in self.users] if self.users is not None else None


class KeyPair(Resource):
    """SSH key metadata. Private key material is write-only."""

    public_key: str | None = Field(default=None, alias="publicKey")
    private_key_hash: str | None = Field(default=None, alias="privateKeyHash")


class CredentialType(BaseModel):
    code: str
    name: str | None = None


class Credential(Resource):
    """Credential metadata. The API can use username to hold an access key."""

    description: str | None = None
    enabled: bool | None = None
    type: CredentialType | None = None


class CypherEntry(Resource):
    """Cypher key metadata without decrypted data."""

    item_key: str = Field(alias="itemKey")
    lease_duration: int | None = None


class CypherSecret(CypherEntry):
    """A decrypted Cypher string excluded from representation and serialization."""

    value: SecretStr = Field(repr=False, exclude=True)
