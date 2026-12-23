"""Tests for network models and resources."""

from typing import Any
from unittest.mock import MagicMock

import pytest

from mtn_cloud.config import MTNCloudConfig
from mtn_cloud.exceptions import MTNCloudError, NotFoundError
from mtn_cloud.models.network import Network, NetworkCreate, NetworkUpdate
from mtn_cloud.resources.networks import NetworksResource

from .conftest import SAMPLE_NETWORK, nested_value

SAMPLE_SUBNET = {
    "id": 26,
    "name": "test-subnet",
    "status": {"enumType": "com.morpheus.NetworkSubnet$Status", "name": "AVAILABLE"},
    "cidr": "192.168.1.0/24",
    "gateway": "192.168.1.1",
    "dhcpServer": True,
    "network": {"id": 298, "name": "test-network"},
    "type": {"id": 6, "code": "openstackSubnet", "name": "OpenStack Subnet"},
    "active": True,
}

SAMPLE_NETWORK_POOL = {
    "id": 9,
    "name": "sdk-pool-1",
    "type": {"id": 1, "name": "Morpheus", "code": "morpheus"},
    "ipCount": 51,
    "freeCount": 50,
    "poolEnabled": True,
    "gateway": "10.252.69.1",
    "ipRanges": [
        {"id": 11, "startAddress": "10.252.69.10", "endAddress": "10.252.69.60"},
    ],
}

SAMPLE_NETWORK_POOL_IP = {
    "id": 100,
    "networkPoolId": 9,
    "ipType": "used",
    "ipAddress": "10.252.69.10",
    "hostname": "app-01",
}

SAMPLE_NETWORK_TYPES = {
    "networkTypes": [
        {
            "id": 1,
            "name": "OpenStack Network",
            "code": "openstackNetwork",
            "category": "openstack",
            "creatable": True,
            "deletable": True,
            "hasCidr": True,
            "hasFloatingIps": True,
            "optionTypes": [],
        },
        {
            "id": 2,
            "name": "Azure Network",
            "code": "azureNetwork",
            "category": "azure",
            "creatable": True,
            "deletable": True,
            "hasCidr": True,
            "hasFloatingIps": False,
            "optionTypes": [],
        },
    ]
}


@pytest.fixture
def resource(mock_http: MagicMock) -> NetworksResource:
    """Return a networks resource backed by a mocked HTTP client."""
    return NetworksResource(mock_http)


class TestNetworkModel:
    """Tests for Network model."""

    @pytest.mark.parametrize(
        ("field", "expected"),
        [
            ("id", 298),
            ("name", "test-network"),
            ("type_code", "openstackNetwork"),
            ("type_name", "OpenStack Network"),
            ("cloud_id", 1),
        ],
    )
    def test_parse_network_field(self, field: str, expected: Any) -> None:
        """Parse network fields."""
        network = Network.model_validate(SAMPLE_NETWORK)

        assert getattr(network, field) == expected

    def test_parse_network_type(self) -> None:
        """Parse nested network type details."""
        network = Network.model_validate(SAMPLE_NETWORK)

        assert network.type is not None


class TestNetworkPayloadModels:
    """Tests for network payload models."""

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("network.name", "mtn-openstack-net"),
            ("network.zone.id", 1),
            ("network.site.id", 10),
            ("network.type.id", 7),
            ("network.cidr", "192.168.10.0/24"),
            ("network.dnsPrimary", "8.8.8.8"),
            ("network.visibility", "private"),
            ("network.zonePool.id", 230),
            ("network.tenants", [{"id": 1}, {"id": 2}]),
            ("network.resourcePermission.all", True),
        ],
    )
    def test_create_payload_field(self, path: str, expected: Any) -> None:
        """Build create payload fields."""
        payload = NetworkCreate(
            name="mtn-openstack-net",
            cloud_id=1,
            group_id=10,
            type_id=7,
            resource_pool_id=230,
            cidr="192.168.10.0/24",
            gateway="192.168.10.1",
            dns_primary="8.8.8.8",
            visibility="private",
            tenant_ids=[1, 2],
            resource_permission_all=True,
        ).to_api_payload()

        assert nested_value(payload, path) == expected

    def test_network_accepts_null_labels(self) -> None:
        """Coerce a null labels field from the API into an empty list."""
        network = Network.model_validate({"id": 1, "name": "n", "labels": None})

        assert network.labels == []

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("network.description", "updated"),
            ("network.assignPublicIp", False),
            ("network.tenants", [{"id": 1}]),
            ("network.resourcePermissions.sites", [{"id": 99}]),
        ],
    )
    def test_update_payload_field(self, path: str, expected: Any) -> None:
        """Build update payload fields."""
        payload = NetworkUpdate(
            description="updated",
            assign_public_ip=False,
            tenant_ids=[1],
            resource_permission_site_ids=[99],
        ).to_api_payload()

        assert nested_value(payload, path) == expected

    def test_update_payload_omits_display_name(self) -> None:
        """Omit unset display name from update payloads."""
        payload = NetworkUpdate(description="updated").to_api_payload()

        assert "displayName" not in payload["network"]


class TestNetworksResource:
    """Tests for NetworksResource."""

    def test_list_network_count(self, resource: NetworksResource, mock_http: MagicMock) -> None:
        """Return matching networks."""
        mock_http.get.return_value = {"networks": [SAMPLE_NETWORK]}

        assert len(resource.list(cloud_id=1)) == 1

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("args.0", "/networks"),
            ("kwargs.params.zoneId", 1),
        ],
    )
    def test_list_request(
        self,
        resource: NetworksResource,
        mock_http: MagicMock,
        path: str,
        expected: Any,
    ) -> None:
        """Send expected network list request."""
        mock_http.get.return_value = {"networks": [SAMPLE_NETWORK]}

        resource.list(cloud_id=1)

        assert nested_value(_call_data(mock_http.get.call_args), path) == expected

    def test_get_network_id(self, resource: NetworksResource, mock_http: MagicMock) -> None:
        """Return fetched network data."""
        mock_http.get.return_value = {"network": SAMPLE_NETWORK}

        assert resource.get(298).id == 298

    def test_get_network_path(self, resource: NetworksResource, mock_http: MagicMock) -> None:
        """Call the expected network detail endpoint."""
        mock_http.get.return_value = {"network": SAMPLE_NETWORK}

        resource.get(298)

        mock_http.get.assert_called_with("/networks/298")

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("args.0", "/networks"),
            ("kwargs.json.network.site.id", 10),
            ("kwargs.json.network.zone.id", 1),
            ("kwargs.json.network.type.id", 8),
        ],
    )
    def test_create_network_request(
        self,
        resource: NetworksResource,
        mock_http: MagicMock,
        path: str,
        expected: Any,
    ) -> None:
        """Send expected network create request."""
        mock_http.post.return_value = {"network": SAMPLE_NETWORK}

        self._create_network(resource)

        assert nested_value(_call_data(mock_http.post.call_args), path) == expected

    def test_create_network_id(self, resource: NetworksResource, mock_http: MagicMock) -> None:
        """Return the created network."""
        mock_http.post.return_value = {"network": SAMPLE_NETWORK}

        assert self._create_network(resource).id == 298

    @pytest.mark.parametrize(
        ("field", "expected"),
        [
            ("id", 298),
            ("description", "updated"),
        ],
    )
    def test_update_network_field(
        self,
        resource: NetworksResource,
        mock_http: MagicMock,
        field: str,
        expected: Any,
    ) -> None:
        """Return the updated network."""
        mock_http.put.return_value = {"network": {**SAMPLE_NETWORK, "description": "updated"}}

        assert getattr(resource.update(298, description="updated"), field) == expected

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("args.0", "/networks/298"),
            ("kwargs.json.network.description", "updated"),
        ],
    )
    def test_update_network_request(
        self,
        resource: NetworksResource,
        mock_http: MagicMock,
        path: str,
        expected: Any,
    ) -> None:
        """Send expected network update request."""
        mock_http.put.return_value = {"network": {**SAMPLE_NETWORK, "description": "updated"}}

        resource.update(298, description="updated")

        assert nested_value(_call_data(mock_http.put.call_args), path) == expected
        assert "labels" not in mock_http.put.call_args.kwargs["json"]["network"]

    def test_replace_labels_preserves_peering(
        self, resource: NetworksResource, mock_http: MagicMock
    ) -> None:
        mock_http.config = MTNCloudConfig(default_labels=["dev"])
        mock_http.get.return_value = {
            "network": {**SAMPLE_NETWORK, "labels": ["old", "pcx-group:mesh"]}
        }
        mock_http.put.return_value = {"network": SAMPLE_NETWORK}

        resource.update(298, labels=["dev", "app"])

        assert mock_http.put.call_args.kwargs["json"]["network"]["labels"] == [
            "dev",
            "app",
            "pcx-group:mesh",
        ]

    def test_delete_network(self, resource: NetworksResource, mock_http: MagicMock) -> None:
        """Delete a network by ID."""
        mock_http.delete.return_value = {"success": True}

        assert resource.delete(298) is True
        mock_http.delete.assert_called_with("/networks/298", params=None)

    def test_list_subnet_count(self, resource: NetworksResource, mock_http: MagicMock) -> None:
        """Return subnets for a network."""
        mock_http.get.return_value = {"subnets": [SAMPLE_SUBNET]}

        assert len(resource.list_subnets(298)) == 1

    def test_list_subnet_network_id(
        self,
        resource: NetworksResource,
        mock_http: MagicMock,
    ) -> None:
        """Parse subnet network relationship."""
        mock_http.get.return_value = {"subnets": [SAMPLE_SUBNET]}

        subnet = resource.list_subnets(298)[0]
        assert subnet.network_id == 298
        assert subnet.status == "AVAILABLE"

    def test_list_subnet_path(self, resource: NetworksResource, mock_http: MagicMock) -> None:
        """Call the expected subnet list endpoint."""
        mock_http.get.return_value = {"subnets": [SAMPLE_SUBNET]}

        resource.list_subnets(298)

        mock_http.get.assert_called_with("/networks/298/subnets")

    @pytest.mark.parametrize(
        ("field", "expected"),
        [
            ("code", "openstackNetwork"),
            ("is_openstack", True),
        ],
    )
    def test_list_openstack_network_type_field(
        self,
        resource: NetworksResource,
        mock_http: MagicMock,
        field: str,
        expected: Any,
    ) -> None:
        """Return only OpenStack network types."""
        mock_http.get.return_value = SAMPLE_NETWORK_TYPES

        assert getattr(resource.list_types(openstack_only=True)[0], field) == expected

    @pytest.mark.parametrize(
        ("field", "expected"),
        [
            ("name", "sdk-pool-1"),
            ("free_count", 50),
            ("ip_ranges.0.start_address", "10.252.69.10"),
        ],
    )
    def test_list_pool_field(
        self,
        resource: NetworksResource,
        mock_http: MagicMock,
        field: str,
        expected: Any,
    ) -> None:
        """Parse network pool fields."""
        mock_http.get.return_value = {"networkPools": [SAMPLE_NETWORK_POOL]}
        pool = resource.list_pools(phrase="sdk")[0]

        assert nested_value({"pool": pool.model_dump()}, f"pool.{field}") == expected

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("args.0", "/networks/pools"),
            ("kwargs.params.phrase", "sdk"),
        ],
    )
    def test_list_pool_request(
        self,
        resource: NetworksResource,
        mock_http: MagicMock,
        path: str,
        expected: Any,
    ) -> None:
        """Send expected network pool list request."""
        mock_http.get.return_value = {"networkPools": [SAMPLE_NETWORK_POOL]}

        resource.list_pools(phrase="sdk")

        assert nested_value(_call_data(mock_http.get.call_args), path) == expected

    @pytest.mark.parametrize(("field", "expected"), [("id", 9), ("ip_count", 51)])
    def test_get_pool_field(
        self,
        resource: NetworksResource,
        mock_http: MagicMock,
        field: str,
        expected: Any,
    ) -> None:
        """Return a network pool by ID."""
        mock_http.get.return_value = {"networkPool": SAMPLE_NETWORK_POOL}

        assert getattr(resource.get_pool(9), field) == expected

    def test_get_pool_path(self, resource: NetworksResource, mock_http: MagicMock) -> None:
        """Call the expected network pool detail endpoint."""
        mock_http.get.return_value = {"networkPool": SAMPLE_NETWORK_POOL}

        resource.get_pool(9)

        mock_http.get.assert_called_with("/networks/pools/9")

    @pytest.mark.parametrize(
        ("field", "expected"),
        [
            ("ip_address", "10.252.69.10"),
            ("hostname", "app-01"),
        ],
    )
    def test_list_pool_ip_field(
        self,
        resource: NetworksResource,
        mock_http: MagicMock,
        field: str,
        expected: Any,
    ) -> None:
        """Parse network pool IP fields."""
        mock_http.get.return_value = {"networkPoolIps": [SAMPLE_NETWORK_POOL_IP]}

        assert getattr(resource.list_pool_ips(9, hostname="app-01")[0], field) == expected

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("args.0", "/networks/pools/9/ips"),
            ("kwargs.params.hostname", "app-01"),
        ],
    )
    def test_list_pool_ip_request(
        self,
        resource: NetworksResource,
        mock_http: MagicMock,
        path: str,
        expected: Any,
    ) -> None:
        """Send expected network pool IP request."""
        mock_http.get.return_value = {"networkPoolIps": [SAMPLE_NETWORK_POOL_IP]}

        resource.list_pool_ips(9, hostname="app-01")

        assert nested_value(_call_data(mock_http.get.call_args), path) == expected

    @staticmethod
    def _create_network(resource: NetworksResource) -> Network:
        return resource.create(
            name="test-network",
            cloud_id=1,
            group_id=10,
            type_id=8,
            cidr="192.168.1.0/24",
            gateway="192.168.1.1",
        )


def _call_data(call_args: Any) -> dict[str, Any]:
    return {"args": list(call_args.args), "kwargs": call_args.kwargs}


def test_get_by_name_rejects_ambiguous_networks(mock_http: MagicMock) -> None:
    mock_http.get.return_value = {
        "networks": [
            {"id": 1, "name": "app"},
            {"id": 2, "name": "app"},
        ]
    }
    with pytest.raises(ValueError, match="ambiguous"):
        NetworksResource(mock_http).get_by_name("app", cloud_id=4)


def test_get_by_name_uses_exact_match(mock_http: MagicMock) -> None:
    mock_http.get.return_value = {
        "networks": [
            {"id": 1, "name": "app-other"},
            {"id": 2, "name": "app"},
        ]
    }
    assert NetworksResource(mock_http).get_by_name("app", cloud_id=4).id == 2
    assert mock_http.get.call_args.kwargs["params"]["zoneId"] == 4


def test_get_by_name_rejects_ambiguity_across_pages(mock_http: MagicMock) -> None:
    first_page = [{"id": 1, "name": "app"}] + [
        {"id": network_id, "name": f"app-{network_id}"} for network_id in range(2, 101)
    ]
    mock_http.get.side_effect = [
        {"networks": first_page},
        {"networks": [{"id": 101, "name": "app"}]},
    ]

    with pytest.raises(ValueError, match="ambiguous"):
        NetworksResource(mock_http).get_by_name("app", cloud_id=4)

    assert mock_http.get.call_count == 2
    first_request, second_request = mock_http.get.call_args_list
    assert first_request.args == ("/networks",)
    assert first_request.kwargs["params"] == {"max": 100, "name": "app", "zoneId": 4}
    assert second_request.args == ("/networks",)
    assert second_request.kwargs["params"] == {
        "max": 100,
        "offset": 100,
        "name": "app",
        "zoneId": 4,
    }


def test_list_subnets_rejects_unrelated_networks(mock_http: MagicMock) -> None:
    from mtn_cloud.exceptions import MTNCloudError

    mock_http.get.return_value = {
        "subnets": [
            SAMPLE_SUBNET,
            {"id": 999, "cidr": "10.0.0.0/24", "network": {"id": 999}},
        ]
    }
    with pytest.raises(MTNCloudError, match="matching parent network"):
        NetworksResource(mock_http).list_subnets(298)


PRIVATE = {"id": 1, "name": "private", "code": "openstackPrivate"}
SCOPED = dict(
    SAMPLE_NETWORK,
    id=298,
    name="app",
    site={"id": 1},
    zone={"id": 2},
    zonePool={"id": 3},
    type=PRIVATE,
)
SITE = {"group": {"id": 1, "cloudIds": [2]}}
PROJECTS = {"data": [{"id": 3, "name": "prod"}]}
DETAIL = {"network": SCOPED}


def test_scoped_discovery_expands_sparse_rows(sdk, mock_http):
    rows = [
        {"id": 298, "name": "app"},
        dict(SCOPED, id=4, site={"id": 2}),
        dict(SCOPED, id=5, zone={"id": 8}),
        dict(SCOPED, id=6, zonePool={"id": 9}),
    ]
    listing = {"networks": rows}
    mock_http.get.side_effect = [
        SITE,
        PROJECTS,
        listing,
        DETAIL,
        {"networks": rows[:1] + rows[2:]},
        DETAIL,
        DETAIL,
        {"networks": [SCOPED]},
        {"network": dict(SCOPED, name="other")},
    ]
    nets = sdk.networks
    assert [n.id for n in nets.discover(group=1, resource_pool="prod")] == [298]
    assert nets.get_by_name("app", cloud_id=2, project_id=3, include_details=True).id == 298
    with pytest.raises(MTNCloudError, match="changed"):
        nets.get_by_name("app", include_details=True)
    with pytest.raises(ValueError, match="group"):
        nets.discover(resource_pool="prod")


def test_network_provision_waits_for_primary_subnet(sdk, mock_http, immediate_polling):
    types = {"networkTypes": [PRIVATE]}
    mock_http.get.side_effect = [
        SITE,
        PROJECTS,
        types,
        NotFoundError("pending"),
        DETAIL,
        {"network": dict(SCOPED, subnets=[SAMPLE_SUBNET])},
        SITE,
        PROJECTS,
        types,
        {"network": dict(SCOPED, zonePool={"id": 7})},
    ]
    mock_http.post.return_value = DETAIL

    def provision():
        return sdk.networks.provision(
            "app",
            group=1,
            resource_pool="prod",
            type="private",
            cidr=SAMPLE_SUBNET["cidr"],
            labels=["ops"],
            active=True,
            dhcp_server=True,
            assign_public_ip=False,
            dns_secondary="192.168.1.2",
            allow_static_override=False,
        )

    assert provision().subnet_ids == [26]
    assert mock_http.post.call_args.kwargs["json"]["network"]["assignPublicIp"] is False
    with pytest.raises(MTNCloudError, match="placement") as exc:
        provision()
    assert exc.value.response == {"network_id": 298}


def test_network_type_selection_and_ipv4_requirement(sdk, mock_http):
    nets = sdk.networks
    mock_http.get.side_effect = [
        {"networkType": PRIVATE},
        SITE,
        {"networkTypes": [PRIVATE]},
        {"networkTypes": []},
        {"networkTypes": [PRIVATE, dict(PRIVATE, id=2)]},
    ]
    with pytest.raises(ValueError, match="IPv4"):
        nets.create("app", cloud_id=2, group_id=1, type_id=1, cidr="2001:db8::/64")
    with pytest.raises(ValueError, match="resource_pool"):
        nets.provision("app", group=1, type="private")
    with pytest.raises(NotFoundError):
        nets.get_type_by_name("absent")
    with pytest.raises(ValueError, match="ambiguous"):
        nets.get_type_by_name("private")
    mock_http.post.assert_not_called()


def test_network_settings_and_permission_envelopes():
    settings = {
        "name": "app",
        "display_name": "App",
        "description": "ops",
        "cidr": "10.0.0.0/24",
        "gateway": "10.0.0.1",
        "dns_primary": "10.0.0.2",
        "dns_secondary": "10.0.0.3",
        "vlan_id": 23,
        "switch_id": "sw",
        "pool_id": 2,
        "active": True,
        "dhcp_server": False,
        "network_domain_id": 3,
        "search_domains": "example.org",
        "network_proxy_id": 4,
        "appliance_url_proxy_bypass": False,
        "no_proxy": "localhost",
        "allow_static_override": False,
        "visibility": "private",
        "resource_permission_all": False,
        "resource_permission_site_ids": [1],
    }
    create = NetworkCreate(**settings, cloud_id=2, group_id=1).to_api_payload()["network"]
    update = NetworkUpdate(**settings).to_api_payload()["network"]
    assert create.pop("resourcePermission") == {"all": False, "sites": [1]}
    assert update.pop("resourcePermissions") == {"all": False, "sites": [{"id": 1}]}
    assert create == dict(update, site={"id": 1}, zone={"id": 2})
    assert update["networkProxy"] == {"id": 4} and update["dhcpServer"] is False


def test_network_update_preserves_peering_labels(sdk, mock_http):
    nets = sdk.networks
    mock_http.get.side_effect = [
        {"network": dict(SCOPED, labels=["pcx-group:ops"])},
        {"network": dict(SCOPED, labels=["web", "pcx-group:ops"])},
    ]
    mock_http.put.side_effect = [{"success": True}, {"network": {"id": 8}}]
    with pytest.raises(ValueError, match="peering"):
        nets.update(298, labels=["pcx-group:other"])
    assert nets.update(298, labels=["web"], timeout=5).effective_labels == ["web"]
    assert mock_http.put.call_args.kwargs["json"]["network"]["labels"] == ["web", "pcx-group:ops"]
    with pytest.raises(MTNCloudError, match="different ID"):
        nets.update(298, name="renamed")


def test_network_removal_tracks_terminal_errors(sdk, mock_http, immediate_polling):
    gone = NotFoundError("gone")
    removing = {"network": dict(SCOPED, status="removing")}
    mock_http.get.side_effect = [
        DETAIL,
        removing,
        gone,
        gone,
        removing,
        gone,
        {"network": dict(SCOPED, status="failed")},
    ]
    for _ in range(3):
        assert sdk.networks.delete(298, wait=True)
    mock_http.delete.assert_called_once()
    with pytest.raises(MTNCloudError, match="failed"):
        sdk.networks.wait_until_deleted(298)


def test_subnet_project_and_parent_identity(sdk, mock_http):
    nets = sdk.networks
    row = {"subnet": SAMPLE_SUBNET}
    inventory = {"subnets": [SAMPLE_SUBNET]}
    mock_http.get.side_effect = [
        inventory,
        {"networks": [{"id": 298}]},
        DETAIL,
        row,
        row,
        {"subnets": [], "meta": {"total": 1}},
        inventory,
        {"subnets": []},
        {"subnets": [SAMPLE_SUBNET, dict(SAMPLE_SUBNET, id=27)]},
    ]
    assert nets.list_all_subnets(project_id=3)[0].network_id == 298
    assert nets.get_subnet(26, network_id=298).name == "test-subnet"
    with pytest.raises(MTNCloudError, match="parent"):
        nets.get_subnet(26, network_id=299)
    assert nets.get_subnet_by_name("test-subnet", network_id=298).id == 26
    with pytest.raises(NotFoundError):
        nets.get_subnet_by_name("test-subnet")
    with pytest.raises(ValueError, match="ambiguous"):
        nets.get_subnet_by_name("test-subnet")


def test_subnet_wait_checks_network_and_cidr(sdk, mock_http, immediate_polling):
    rows = [SAMPLE_SUBNET, {"id": 27, "cidr": "10.1.0.0/24"}]
    detail = {"network": dict(SCOPED, subnets=rows)}
    mock_http.get.side_effect = [
        NotFoundError("pending"),
        detail,
        detail,
        {"network": dict(SCOPED, status="failed")},
    ]
    assert sdk.networks.wait_for_subnet(298, cidr=rows[1]["cidr"]).network_id == 298
    with pytest.raises(ValueError, match="Multiple"):
        sdk.networks.wait_for_subnet(298)
    with pytest.raises(MTNCloudError, match="failed"):
        sdk.networks.wait_for_subnet(298)


def test_ip_pool_rejects_inclusive_overlap_before_writing(sdk, mock_http):
    from mtn_cloud.models.network_services import IPRange

    with pytest.raises(ValueError, match="end"):
        IPRange(start_address="10.0.0.3", end_address="10.0.0.1")
    first = IPRange(start_address="10.0.0.1", end_address="10.0.0.5")
    second = IPRange(start_address="10.0.0.5", end_address="10.0.0.8")
    with pytest.raises(ValueError, match="overlap"):
        sdk.ip_pools.create("ops", ip_ranges=[second, first])
    mock_http.post.return_value = mock_http.put.return_value = {"networkPool": {"id": 3}}
    pool = sdk.ip_pools.create("ops", ip_ranges=[first], netmask="255.255.255.0")
    sdk.ip_pools.update(pool.id, name="ops", ip_ranges=[second])
    mock_http.post.assert_called_once()
    assert mock_http.put.call_args.kwargs["json"]["networkPool"]["ipRanges"] == [
        {"startAddress": "10.0.0.5", "endAddress": "10.0.0.8"}
    ]


def test_domain_secret_and_inventory_fallback(managed_api, mock_http):
    domains = managed_api.network_domains
    saved = domains.create("app", domain_controller=True, domain_password="private-value")
    assert "private-value" not in saved.model_dump_json()
    assert mock_http.post.call_args.kwargs["sensitive"]
    domains.update(1, active=False)
    assert mock_http.put.call_args.kwargs["json"] == {"networkDomain": {"active": False}}
    mock_http.get.side_effect = [
        NotFoundError("missing"),
        {"networkDomains": [{"id": 1, "name": "app"}]},
    ]
    assert domains.get(1).name == "app"
