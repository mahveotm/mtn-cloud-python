"""Tests for instance models and resources."""

from typing import Any
from unittest.mock import MagicMock

import pytest

from mtn_cloud.config import MTNCloudConfig
from mtn_cloud.exceptions import NotFoundError, ValidationError
from mtn_cloud.models.group import Group
from mtn_cloud.models.instance import (
    Instance,
    InstanceCreate,
    InstanceNetwork,
    InstanceUpdate,
    InstanceVolume,
)
from mtn_cloud.resources.instances import InstancesResource

from .conftest import SAMPLE_INSTANCE, SAMPLE_INSTANCES_LIST, nested_value


@pytest.fixture
def resource(mock_http: MagicMock) -> InstancesResource:
    """Return an instances resource backed by a mocked HTTP client."""
    return InstancesResource(mock_http)


@pytest.fixture
def create_kwargs() -> dict[str, Any]:
    """Return valid instance creation arguments."""
    return {
        "name": "MyInstanceName",
        "cloud": "MTNNG_CLOUD_AZ_1",
        "type": "MTN-CS10",
        "group_id": 621,
        "layout": 327,
        "plan": 6923,
        "resource_pool_id": "pool-214",
    }


class TestInstanceModel:
    """Tests for Instance model."""

    @pytest.mark.parametrize(
        ("field", "expected"),
        [
            ("id", 123),
            ("name", "test-instance"),
            ("status", "running"),
            ("ip_address", "192.168.1.100"),
        ],
    )
    def test_parse_instance_field(self, field: str, expected: Any) -> None:
        """Parse API response fields."""
        instance = Instance.model_validate(SAMPLE_INSTANCE)

        assert getattr(instance, field) == expected

    @pytest.mark.parametrize(
        ("field", "expected"),
        [
            ("primary_ip", "192.168.1.100"),
            ("is_running", True),
            ("is_stopped", False),
        ],
    )
    def test_running_instance_property(self, field: str, expected: Any) -> None:
        """Expose computed properties for running instances."""
        instance = Instance.model_validate(SAMPLE_INSTANCE)

        assert getattr(instance, field) == expected

    @pytest.mark.parametrize(
        ("status", "field", "expected"),
        [
            ("stopped", "is_running", False),
            ("stopped", "is_stopped", True),
            ("off", "is_stopped", True),
        ],
    )
    def test_status_property(self, status: str, field: str, expected: bool) -> None:
        """Expose status helpers for stopped variants."""
        instance = Instance.model_validate({**SAMPLE_INSTANCE, "status": status})

        assert getattr(instance, field) is expected

    @pytest.mark.parametrize("expected", ["123", "test-instance"])
    def test_instance_str_contains_identity(self, expected: str) -> None:
        """Include stable identity fields in string output."""
        instance = Instance.model_validate(SAMPLE_INSTANCE)

        assert expected in str(instance)


class TestInstanceCreate:
    """Tests for InstanceCreate model."""

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("instance.name", "MyInstanceName"),
            ("instance.cloud", "MTNNG_CLOUD_AZ_1"),
            ("instance.type", "MTN-CS10"),
            ("instance.instanceType.code", "MTN-CS10"),
            ("instance.site.id", 621),
            ("instance.layout.id", 327),
            ("instance.plan.id", 6923),
            ("config.resourcePoolId", "pool-214"),
        ],
    )
    def test_create_payload_field(
        self,
        create_kwargs: dict[str, Any],
        path: str,
        expected: Any,
    ) -> None:
        """Build required create payload fields."""
        payload = InstanceCreate(**create_kwargs).to_api_payload()

        assert nested_value(payload, path) == expected

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("config.resourcePoolId", "pool-214"),
            ("config.availabilityZone", "Lagos-AZ-1-fd1"),
            ("config.securityGroup", "default"),
            ("config.osExternalNetworkId", "public-network-01"),
        ],
    )
    def test_create_payload_config_field(
        self,
        create_kwargs: dict[str, Any],
        path: str,
        expected: Any,
    ) -> None:
        """Build MTN Cloud provisioning config fields."""
        create = InstanceCreate(
            **create_kwargs,
            availability_zone="Lagos-AZ-1-fd1",
            security_group="default",
            os_external_network_id="public-network-01",
        )

        assert nested_value(create.to_api_payload(), path) == expected

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("volumes.0.name", "root"),
            ("volumes.0.size", 10),
            ("volumes.0.storageType", 11),
        ],
    )
    def test_create_payload_volume_field(
        self,
        create_kwargs: dict[str, Any],
        path: str,
        expected: Any,
    ) -> None:
        """Build volume payload fields."""
        create = InstanceCreate(
            **create_kwargs,
            volumes=[InstanceVolume(name="root", size=10, storage_type=11)],
        )

        assert nested_value(create.to_api_payload(), path) == expected

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("networkInterfaces.0.network.id", "network-298"),
            ("networkInterfaces.0.ipAddress", "192.168.100.40"),
            ("networkInterfaces.0.ipMode", "static"),
        ],
    )
    def test_create_payload_network_field(
        self,
        create_kwargs: dict[str, Any],
        path: str,
        expected: Any,
    ) -> None:
        """Build network interface payload fields."""
        create = InstanceCreate(
            **create_kwargs,
            network_interfaces=[
                InstanceNetwork(network_id="network-298", ip_address="192.168.100.40")
            ],
        )

        assert nested_value(create.to_api_payload(), path) == expected


class TestInstanceUpdate:
    """Tests for InstanceUpdate model."""

    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("instance.name", "updated-name"),
            ("instance.description", "Updated description"),
        ],
    )
    def test_update_payload_field(self, path: str, expected: str) -> None:
        """Build update payload fields."""
        update = InstanceUpdate(name="updated-name", description="Updated description")

        assert nested_value(update.to_api_payload(), path) == expected

    def test_update_partial_includes_set_field(self) -> None:
        """Include provided update fields."""
        payload = InstanceUpdate(name="new-name").to_api_payload()

        assert "name" in payload["instance"]

    def test_update_partial_excludes_unset_field(self) -> None:
        """Omit absent update fields."""
        payload = InstanceUpdate(name="new-name").to_api_payload()

        assert "description" not in payload["instance"]


class TestInstancesResource:
    """Tests for InstancesResource."""

    def test_list_instances_count(self, resource: InstancesResource, mock_http: MagicMock) -> None:
        """Return all instances from the list endpoint."""
        mock_http.get.return_value = SAMPLE_INSTANCES_LIST

        assert len(resource.list()) == 2

    @pytest.mark.parametrize(("index", "expected"), [(0, "test-instance"), (1, "test-instance-2")])
    def test_list_instance_name(
        self,
        resource: InstancesResource,
        mock_http: MagicMock,
        index: int,
        expected: str,
    ) -> None:
        """Parse listed instance names."""
        mock_http.get.return_value = SAMPLE_INSTANCES_LIST

        assert resource.list()[index].name == expected

    def test_list_uses_get(self, resource: InstancesResource, mock_http: MagicMock) -> None:
        """Call the list endpoint once."""
        mock_http.get.return_value = SAMPLE_INSTANCES_LIST

        resource.list()

        mock_http.get.assert_called_once()

    @pytest.mark.parametrize(("field", "expected"), [("id", 123), ("name", "test-instance")])
    def test_get_instance_field(
        self,
        resource: InstancesResource,
        mock_http: MagicMock,
        field: str,
        expected: Any,
    ) -> None:
        """Return parsed instance data from the get endpoint."""
        mock_http.get.return_value = {"instance": SAMPLE_INSTANCE}

        assert getattr(resource.get(123), field) == expected

    def test_get_instance_path(self, resource: InstancesResource, mock_http: MagicMock) -> None:
        """Call the expected get endpoint."""
        mock_http.get.return_value = {"instance": SAMPLE_INSTANCE}

        resource.get(123)

        mock_http.get.assert_called_with("/instances/123")

    def test_get_instance_embedded_addresses(
        self, resource: InstancesResource, mock_http: MagicMock
    ) -> None:
        """Resolve the live OpenStack response without another request or IP guessing."""
        payload = {
            "id": 4665,
            "status": "running",
            "ipAddress": None,
            "externalIp": None,
            "containerDetails": [
                {
                    "internalIp": "10.10.2.3",
                    "ip": "102.88.134.208",
                    "server": {"internalIp": "10.10.2.3", "externalIp": "102.88.134.208"},
                }
            ],
        }
        mock_http.get.return_value = {"instance": payload}
        instance = resource.get(4665)
        assert (instance.ip_address, instance.external_ip) == ("10.10.2.3", "102.88.134.208")
        assert instance.primary_ip == "10.10.2.3"
        mock_http.get.assert_called_once_with("/instances/4665")
        assert payload["ipAddress"] is None
        assert payload["externalIp"] is None

        explicit = Instance.model_validate(
            {**payload, "ipAddress": "10.0.0.1", "externalIp": "203.0.113.1"}
        )
        assert (explicit.ip_address, explicit.external_ip) == ("10.0.0.1", "203.0.113.1")
        private_only = Instance.model_validate(
            {**payload, "containerDetails": [{"internalIp": "10.10.2.3", "ip": "10.10.2.3"}]}
        )
        assert private_only.ip_address == "10.10.2.3"
        assert private_only.external_ip is None

    def test_create_instance_name(self, resource: InstancesResource, mock_http: MagicMock) -> None:
        """Return the created instance."""
        mock_http.post.return_value = {"instance": SAMPLE_INSTANCE}
        mock_http.get.return_value = {"groups": [{"id": 621, "name": "MTNNG_CLOUD_AZ_1"}]}

        instance = resource.create(
            name="MyInstanceName",
            cloud="MTNNG_CLOUD_AZ_1",
            type="MTN-CS10",
            group="MTNNG_CLOUD_AZ_1",
            layout=327,
            plan=6923,
            resource_pool_id="pool-214",
            availability_zone="Lagos-AZ-1-fd1",
            security_group="default",
            os_external_network_id="public-network-01",
        )

        assert instance.name == "test-instance"

    def test_create_instance_posts_once(
        self,
        resource: InstancesResource,
        mock_http: MagicMock,
    ) -> None:
        """Post one create request."""
        mock_http.post.return_value = {"instance": SAMPLE_INSTANCE}
        mock_http.get.return_value = {"groups": [{"id": 621, "name": "MTNNG_CLOUD_AZ_1"}]}

        resource.create(
            name="MyInstanceName",
            cloud="MTNNG_CLOUD_AZ_1",
            type="MTN-CS10",
            group="MTNNG_CLOUD_AZ_1",
            layout=327,
            plan=6923,
            resource_pool_id="pool-214",
        )

        mock_http.post.assert_called_once()

    def test_delete_instance_result(
        self, resource: InstancesResource, mock_http: MagicMock
    ) -> None:
        """Return true when deletion succeeds."""
        mock_http.delete.return_value = {"success": True}

        assert resource.delete(123) is True

    def test_delete_instance_uses_delete(
        self,
        resource: InstancesResource,
        mock_http: MagicMock,
    ) -> None:
        """Call the delete endpoint."""
        mock_http.delete.return_value = {"success": True}

        resource.delete(123)

        mock_http.delete.assert_called_once()

    @pytest.mark.parametrize(
        ("method_name", "path"),
        [
            ("start", "/instances/123/start"),
            ("stop", "/instances/123/stop"),
            ("restart", "/instances/123/restart"),
        ],
    )
    def test_instance_action_path(
        self,
        resource: InstancesResource,
        mock_http: MagicMock,
        method_name: str,
        path: str,
    ) -> None:
        """Call the expected action endpoint."""
        mock_http.put.return_value = {"success": True}
        mock_http.get.return_value = {"instance": SAMPLE_INSTANCE}

        getattr(resource, method_name)(123)

        mock_http.put.assert_called_with(path)

    def test_start_instance_returns_refreshed_instance(
        self,
        resource: InstancesResource,
        mock_http: MagicMock,
    ) -> None:
        """Return the refreshed instance after starting."""
        mock_http.put.return_value = {"success": True}
        mock_http.get.return_value = {"instance": SAMPLE_INSTANCE}

        assert resource.start(123).id == 123

    @pytest.mark.parametrize(
        ("filter_name", "filter_value", "param_name", "expected"),
        [
            ("status", "running", "status", "running"),
            ("cloud_id", 1, "zoneId", 1),
            ("group_id", 621, "siteId", 621),
            ("labels", ["prod", "api"], "labels", "prod,api"),
        ],
    )
    def test_list_filter_param(
        self,
        resource: InstancesResource,
        mock_http: MagicMock,
        filter_name: str,
        filter_value: Any,
        param_name: str,
        expected: Any,
    ) -> None:
        """Translate resource filters to API query parameters."""
        mock_http.get.return_value = SAMPLE_INSTANCES_LIST

        resource.list(**{filter_name: filter_value})

        assert mock_http.get.call_args.kwargs["params"][param_name] == expected

    def test_paginate_page_lengths(
        self,
        resource: InstancesResource,
        mock_http: MagicMock,
    ) -> None:
        """Yield pages until a partial page is returned."""
        self._mock_paginated_instances(mock_http)

        pages = list(resource.paginate(page_size=2))

        assert [len(page) for page in pages] == [2, 2, 1]

    def test_paginate_first_item_ids(
        self,
        resource: InstancesResource,
        mock_http: MagicMock,
    ) -> None:
        """Preserve item ordering across pages."""
        self._mock_paginated_instances(mock_http)

        pages = list(resource.paginate(page_size=2))

        assert [page[0].id for page in pages] == [123, 125, 127]

    @pytest.mark.parametrize(
        ("call_index", "param_name", "expected"),
        [
            (0, "max", 2),
            (1, "offset", 2),
            (2, "offset", 4),
        ],
    )
    def test_paginate_request_param(
        self,
        resource: InstancesResource,
        mock_http: MagicMock,
        call_index: int,
        param_name: str,
        expected: int,
    ) -> None:
        """Send expected pagination parameters."""
        self._mock_paginated_instances(mock_http)

        list(resource.paginate(page_size=2))

        assert mock_http.get.call_args_list[call_index].kwargs["params"][param_name] == expected

    def test_paginate_first_request_omits_offset(
        self,
        resource: InstancesResource,
        mock_http: MagicMock,
    ) -> None:
        """Omit offset from the first pagination request."""
        self._mock_paginated_instances(mock_http)

        list(resource.paginate(page_size=2))

        assert "offset" not in mock_http.get.call_args_list[0].kwargs["params"]

    def test_iter_all_instances_count(
        self,
        resource: InstancesResource,
        mock_http: MagicMock,
    ) -> None:
        """Flatten a page into individual instances."""
        mock_http.get.return_value = SAMPLE_INSTANCES_LIST

        assert len(list(resource.iter_all(page_size=5, status="running", cloud_id=1))) == 2

    @pytest.mark.parametrize(("index", "expected"), [(0, 123), (1, 124)])
    def test_iter_all_instance_id(
        self,
        resource: InstancesResource,
        mock_http: MagicMock,
        index: int,
        expected: int,
    ) -> None:
        """Yield parsed instances from flattened iteration."""
        mock_http.get.return_value = SAMPLE_INSTANCES_LIST

        assert list(resource.iter_all(page_size=5))[index].id == expected

    @pytest.mark.parametrize(
        ("param_name", "expected"),
        [
            ("max", 5),
            ("status", "running"),
            ("zoneId", 1),
        ],
    )
    def test_iter_all_request_param(
        self,
        resource: InstancesResource,
        mock_http: MagicMock,
        param_name: str,
        expected: Any,
    ) -> None:
        """Pass filters through flattened iteration."""
        mock_http.get.return_value = SAMPLE_INSTANCES_LIST

        list(resource.iter_all(page_size=5, status="running", cloud_id=1))

        assert mock_http.get.call_args.kwargs["params"][param_name] == expected

    @pytest.mark.parametrize(
        ("kwargs", "message"),
        [
            ({"page_size": 0}, "page_size must be >= 1"),
            ({"start_offset": -1}, "start_offset must be >= 0"),
        ],
    )
    def test_paginate_validation(self, kwargs: dict[str, int], message: str) -> None:
        """Validate pagination arguments."""
        resource = InstancesResource(MagicMock())

        with pytest.raises(ValueError, match=message):
            list(resource.paginate(**kwargs))

    @staticmethod
    def _mock_paginated_instances(mock_http: MagicMock) -> None:
        pages = {
            0: {**SAMPLE_INSTANCES_LIST, "meta": {"total": 5}},
            2: {
                "instances": [
                    {
                        "id": 125,
                        "name": "test-instance-3",
                        "status": "running",
                        "ipAddress": "192.168.1.102",
                    },
                    {
                        "id": 126,
                        "name": "test-instance-4",
                        "status": "running",
                        "ipAddress": "192.168.1.103",
                    },
                ]
            },
            4: {
                "instances": [
                    {
                        "id": 127,
                        "name": "test-instance-5",
                        "status": "stopped",
                        "ipAddress": "192.168.1.104",
                    }
                ]
            },
        }

        def get_side_effect(path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            if path != "/instances":
                raise AssertionError(f"Unexpected path: {path}")
            offset = (params or {}).get("offset", 0)
            return pages.get(offset, {"instances": []})

        mock_http.get.side_effect = get_side_effect


def _provision_group() -> Group:
    """A group with one cloud/zone, for provision helper tests."""
    return Group.model_validate({"id": 621, "name": "MTNNG_CLOUD_AZ_1", "zones": [{"id": 4}]})


class TestProvision:
    """Tests for the guided provision() helper and its resolvers."""

    def test_resolve_plan_id_checks_inventory(self, resource, mock_http):
        mock_http.get.return_value = {"plans": [{"id": 6776, "name": "G2S4"}]}
        with pytest.raises(ValidationError, match="not found"):
            resource._resolve_plan_id(999, zone_id=4, layout_id=327, group_id=621)
        assert resource._resolve_plan_id(6776, zone_id=4, layout_id=327, group_id=621) == 6776

    def test_resolve_plan_id_by_name(
        self, resource: InstancesResource, mock_http: MagicMock
    ) -> None:
        """A plan name resolves to its ID from the live plan list."""
        mock_http.get.return_value = {
            "plans": [{"id": 1, "name": "G1S1"}, {"id": 6776, "name": "G2S4"}]
        }

        assert resource._resolve_plan_id("G2S4", zone_id=4, layout_id=327, group_id=621) == 6776

    def test_resolve_plan_id_unknown_lists_available(
        self, resource: InstancesResource, mock_http: MagicMock
    ) -> None:
        """An unknown plan name raises with the available names."""
        mock_http.get.return_value = {"plans": [{"id": 1, "name": "G1S1"}]}

        with pytest.raises(ValidationError, match="G1S1"):
            resource._resolve_plan_id("G99", zone_id=4, layout_id=327, group_id=621)

    def test_resolve_pool_int_is_normalized(self, resource, mock_http):
        mock_http.get.return_value = {"data": [{"id": 214, "name": "project"}]}
        with pytest.raises(NotFoundError):
            resource._resolve_provision_pool(999, _provision_group())
        assert resource._resolve_provision_pool(214, _provision_group()) == "pool-214"

    def test_resolve_pool_auto_selects_single(
        self, resource: InstancesResource, mock_http: MagicMock
    ) -> None:
        """With exactly one pool, it is auto-selected when none is given."""
        mock_http.get.return_value = {
            "data": [{"id": 230, "value": "pool-230", "name": "only-project"}]
        }

        assert resource._resolve_provision_pool(None, _provision_group()) == "pool-230"

    def test_resolve_pool_multiple_requires_choice(
        self, resource: InstancesResource, mock_http: MagicMock
    ) -> None:
        """With several pools and none given, the error lists them."""
        mock_http.get.return_value = {
            "data": [
                {"id": 1, "value": "pool-1", "name": "alpha"},
                {"id": 2, "value": "pool-2", "name": "beta"},
            ]
        }

        with pytest.raises(ValidationError, match="alpha"):
            resource._resolve_provision_pool(None, _provision_group())

    @pytest.fixture
    def provisioning_api(self, mock_http):
        def route(path: str, params: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
            if path.startswith("/groups"):
                return {"groups": [{"id": 621, "name": "MTNNG_CLOUD_AZ_1", "zones": [{"id": 4}]}]}
            if path.startswith("/instance-types"):
                return {
                    "instanceTypes": [
                        {
                            "id": 1,
                            "name": "CS10",
                            "code": "MTN-CS10",
                            "instanceTypeLayouts": [{"id": 327, "name": "single"}],
                        }
                    ]
                }
            if "service-plans" in path:
                assert params == {
                    "zoneId": 4,
                    "layoutId": 327,
                    "siteId": 621,
                    "resourcePoolId": "pool-230",
                }
                return {"plans": [{"id": 6776, "name": "G2S4", "maxStorage": 20 << 30}]}
            if path == "/networks/8":
                return {
                    "network": {
                        "id": 8,
                        "site": {"id": 621},
                        "zone": {"id": 4},
                        "zonePool": {"id": 230},
                    }
                }
            if path == "/options/zoneSecurityGroup":
                return {"data": [{"id": 17, "name": "dev-default-sg"}]}
            if "zonePools" in path:
                return {"data": [{"id": 230, "value": "pool-230", "name": "my-project"}]}
            raise AssertionError(f"Unexpected path: {path}")

        mock_http.get.side_effect = route
        return mock_http

    def test_provision_waits_for_floating_ip_and_final_power_state(self, provisioning_api, sdk):
        http = provisioning_api
        group = "MTNNG_CLOUD_AZ_1"
        args = {
            "name": "web",
            "group": group,
            "type": "MTN-CS10",
            "plan": "G2S4",
            "network_id": 8,
            "floating_ip_pool": "public",
        }
        routes = {
            "networkRouters": [
                {
                    "id": 1,
                    "externalNetwork": {"id": 3, "name": "public"},
                    "interfaces": [{"network": {"id": 8}}],
                }
            ]
        }
        active = {"instance": {"id": 1, "status": "running", "externalIp": "192.0.2.3"}}
        states = iter([active, active, {"instance": {"id": 1, "status": "stopped"}}])
        original = http.get.side_effect

        def get(path, **kwargs):
            if path == "/networks/routers":
                return routes
            if path.endswith("openstackFloatingIpOptions"):
                return {"data": [{"name": "public", "value": "pool-3"}]}
            if path == "/instances/1":
                return next(states)
            return original(path, **kwargs)

        http.get.side_effect = get
        http.post.return_value = {"instance": {"id": 1}}
        result = sdk.instances.provision(**args, power_state="stopped")
        assert result.is_stopped
        config = http.post.call_args.kwargs["json"]["config"]
        assert config["noAgent"] is False and config["osExternalNetworkId"] == "pool-3"
        http.put.assert_called_once_with("/instances/1/stop", params={"server": "true"})

    def test_conflicting_provision_inputs_never_submit(self, provisioning_api, sdk):
        args = {"name": "web", "group": "MTNNG_CLOUD_AZ_1", "type": "MTN-CS10", "plan": "G2S4"}
        provision = sdk.instances.provision
        with pytest.raises(ValidationError, match="wait=True"):
            provision(**args, power_state="running", wait=False)
        with pytest.raises(ValidationError, match="resource_pool"):
            provision(**args, options={"resourcePoolId": 3})
        with pytest.raises(ValidationError, match="network_id"):
            provision(**args, additional_network_ids=[8])
        with pytest.raises(ValidationError, match="one VM"):
            provision(**args, network_id=8, copies=2)
        with pytest.raises(ValidationError, match="floating address"):
            provision(
                **args, network_id=8, floating_ip_pool="public", os_external_network_id="pool-3"
            )
        provisioning_api.post.assert_not_called()

    def test_provision_dry_run_resolves_config(
        self, resource: InstancesResource, provisioning_api: MagicMock
    ) -> None:
        """dry_run returns the resolved config without creating anything."""

        mock_http = provisioning_api

        config = resource.provision(
            name="web-01",
            type="MTN-CS10",
            group="MTNNG_CLOUD_AZ_1",
            plan="G2S4",
            dry_run=True,
        )

        assert config == {
            "name": "web-01",
            "cloud": "MTNNG_CLOUD_AZ_1",
            "type": "MTN-CS10",
            "group": "MTNNG_CLOUD_AZ_1",
            "layout": 327,
            "plan": 6776,
            "resource_pool_id": "pool-230",
            "availability_zone": None,
            "security_group": "default",
        }
        mock_http.post.assert_not_called()

        mock_http.post.return_value = {"instance": SAMPLE_INSTANCE}
        resource.provision(
            name="web-01",
            type="MTN-CS10",
            group="MTNNG_CLOUD_AZ_1",
            plan=6776,
            resource_pool=230,
            wait=False,
        )
        payload = mock_http.post.call_args.kwargs["json"]
        assert payload["zoneId"] == 4
        assert payload["config"]["resourcePoolId"] == "pool-230"

        explicit = {
            "name": "web-01",
            "type": "MTN-CS10",
            "group": "MTNNG_CLOUD_AZ_1",
            "plan": 6776,
            "network_id": 8,
            "install_agent": False,
            "data_volumes": {"logs": 5},
            "expire_days": 2,
            "wait": False,
        }
        mock_http.config = MTNCloudConfig(
            group=explicit.pop("group"),
            cloud_id=4,
            project="my-project",
            default_labels=("env",),
            default_tags={"app": "default", "owner": "ops"},
        )
        explicit.update(labels=["env", "web"], tags={"app": "site"})
        preview = resource.provision(**explicit, dry_run=True)
        assert preview["instance"]["labels"] == ["env", "web"]
        assert {item["name"]: item["value"] for item in preview["tags"]} == {
            "owner": "ops",
            "app": "site",
        }
        mock_http.post.assert_called_once()
        resource.provision(**explicit)
        assert preview == mock_http.post.call_args.kwargs["json"]
        assert preview["networkInterfaces"] == [
            {"network": {"id": "network-8"}, "primaryInterface": True}
        ]
        assert preview["securityGroups"] == [{"id": 17}]
        assert preview["instance"]["expireDays"] == 2
        assert [(v["size"], v["rootVolume"]) for v in preview["volumes"]] == [
            (20, True),
            (5, False),
        ]

    def test_ambiguous_group_or_wrong_cloud_stops_before_write(self, resource, mock_http):
        group = {"id": 1, "name": "east", "cloudIds": [4]}
        mock_http.get.side_effect = [
            {"groups": [group], "meta": {"total": 2}},
            {"groups": [dict(group, id=2)], "meta": {"total": 2}},
            {"groups": [group]},
        ]
        args = {"name": "web", "type": "linux", "group": "east", "plan": 1}
        with pytest.raises(ValueError, match="ambiguous"):
            resource.provision(**args)
        with pytest.raises(ValueError, match="not attached"):
            resource.provision(**args, cloud_id=5)
        mock_http.post.assert_not_called()


def test_service_plan_discovery_normalizes_numeric_pool(resource, mock_http):
    mock_http.get.return_value = {"plans": [{"id": 7372, "name": "G1S1"}]}
    plans = resource.list_service_plans(
        zone_id=4, layout_id=309, group_id=621, resource_pool_id=230
    )
    assert plans[0]["id"] == 7372
    mock_http.get.assert_called_once_with(
        "/instances/service-plans",
        params={"zoneId": 4, "layoutId": 309, "siteId": 621, "resourcePoolId": "pool-230"},
    )


def test_create_payload_retains_explicit_workflow_settings(create_kwargs):
    payload = InstanceCreate(
        **create_kwargs,
        description="batch",
        environment="dev",
        tags=[{"name": "app", "value": "batch"}],
        copies=2,
        shutdown_days=3,
        create_backup=False,
        workflow_id=10,
        security_groups=["web"],
        ports=[{"port": 443}],
        options={"noAgent": True},
        network_interfaces=[InstanceNetwork(primary_interface=True, network_id="network-8")],
    ).to_api_payload()
    assert payload["config"]["createBackup"] is False and payload["config"]["shutdownDays"] == "3"
    assert payload["instance"]["instanceContext"] == "dev"
    assert payload["copies"] == 2 and payload["taskSetId"] == 10
    assert payload["networkInterfaces"] == [
        {"primaryInterface": True, "network": {"id": "network-8"}}
    ]
    assert payload["securityGroups"] == [{"id": "web"}] and payload["ports"] == [{"port": 443}]


def test_plan_lookup_rejects_ambiguous_or_incomplete_inventory(sdk, mock_http):
    from mtn_cloud.exceptions import MTNCloudError

    scope = {"zone_id": 2, "layout_id": 3, "group_id": 1, "resource_pool_id": 4}
    mock_http.get.side_effect = [
        {"plans": [{"name": "small", "id": 1}, {"name": "small", "id": 2}]},
        {"plans": [{"name": "small", "id": 0}]},
        {"success": False},
    ]
    with pytest.raises(ValidationError, match="ambiguous"):
        sdk.instances.get_service_plan("small", **scope)
    with pytest.raises(ValidationError, match="valid ID"):
        sdk.instances.get_service_plan("small", **scope)
    with pytest.raises(MTNCloudError, match="inventory"):
        sdk.instances.list_service_plans()
