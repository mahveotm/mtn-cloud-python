"""Client entry point for interacting with MTN Cloud."""

from pathlib import Path
from typing import Any

from mtn_cloud.config import MTNCloudConfig
from mtn_cloud.http import HTTPClient
from mtn_cloud.models.user import User
from mtn_cloud.resources.administration import (
    BudgetsResource,
    EnvironmentsResource,
    ScaleThresholdsResource,
    WikiPagesResource,
)
from mtn_cloud.resources.archive_buckets import ArchiveBucketsResource
from mtn_cloud.resources.audits import AuditsResource
from mtn_cloud.resources.automation import (
    ExecuteSchedulesResource,
    JobsResource,
    TasksResource,
    WorkflowsResource,
)
from mtn_cloud.resources.backups import BackupsResource
from mtn_cloud.resources.catalog import AppsResource, CatalogOrderResource, CatalogResource
from mtn_cloud.resources.clouds import CloudsResource
from mtn_cloud.resources.exposure import ExposureResource
from mtn_cloud.resources.groups import GroupsResource
from mtn_cloud.resources.identity import (
    CredentialsResource,
    CypherResource,
    KeyPairsResource,
    RolesResource,
    UserGroupsResource,
    UsersResource,
)
from mtn_cloud.resources.instance_types import InstanceTypesResource
from mtn_cloud.resources.instances import InstancesResource
from mtn_cloud.resources.ip_pools import IPPoolsResource
from mtn_cloud.resources.kubernetes import KubernetesResource
from mtn_cloud.resources.load_balancers import LoadBalancersResource
from mtn_cloud.resources.monitoring import (
    ContactsResource,
    MonitoringAlertsResource,
    MonitoringChecksResource,
    MonitoringGroupsResource,
)
from mtn_cloud.resources.mos import MOSResource
from mtn_cloud.resources.network_domains import NetworkDomainsResource
from mtn_cloud.resources.network_peerings import NetworkPeeringsResource
from mtn_cloud.resources.networks import NetworksResource
from mtn_cloud.resources.placements import PlacementsResource
from mtn_cloud.resources.plans import PlansResource
from mtn_cloud.resources.power_schedules import PowerSchedulesResource
from mtn_cloud.resources.projects import ProjectsResource
from mtn_cloud.resources.recovery import RecoveryResource
from mtn_cloud.resources.routers import RoutersResource
from mtn_cloud.resources.security_groups import SecurityGroupsResource
from mtn_cloud.resources.ssl_certificates import SSLCertificatesResource
from mtn_cloud.resources.storage_buckets import StorageBucketsResource
from mtn_cloud.resources.virtual_images import VirtualImagesResource
from mtn_cloud.resources.volumes import (
    DatastoresResource,
    StorageServersResource,
    VolumesResource,
    VolumeTypesResource,
)


class MTNCloud:
    """
    MTN Cloud client for interacting with the MTN Cloud API.

    This is the main entry point for the SDK. Initialize with your
    API token or credentials to start making API calls.

    Example:
        from mtn_cloud import MTNCloud

        # Initialize with token
        cloud = MTNCloud(token="your-api-token")

        # Or with username/password
        cloud = MTNCloud(
            username="user@example.com",
            password="your-password",
        )

        # List instances
        for instance in cloud.instances.list():
            print(f"{instance.name}: {instance.status}")

        # Create an instance on MTN Cloud
        instance = cloud.instances.create(
            name="MyInstanceName",
            cloud="MTNNG_CLOUD_AZ_1",
            type="MTN-CS10",
            group="MTNNG_CLOUD_AZ_1",
            layout=327,
            plan=6923,
            resource_pool_id="pool-214",
        )

        # Use as context manager
        with MTNCloud(token="xxx") as cloud:
            instances = cloud.instances.list()

    Attributes:
        instances: Manage compute instances
        instance_types: Discover available instance types
        networks: Manage networks
        routers: Manage MTN routers
        clouds: Manage clouds/zones
        groups: Manage groups (sites)
        projects: Discover projects in a group and cloud
        plans: Manage service plans
        storage_buckets: Manage storage buckets and file shares
        archive_buckets: Manage archive buckets and files
        security_groups: Manage security groups and firewall rules
        backups: Manage instance and storage backups
        virtual_images: Discover and manage VM images

    Environment Variables:
        MTN_CLOUD_TOKEN: API access token
        MTN_CLOUD_URL: API URL (default: https://console.cloud.mtn.ng)
        MTN_CLOUD_TIMEOUT: Request timeout in seconds
    """

    def __init__(
        self,
        token: str | None = None,
        username: str | None = None,
        password: str | None = None,
        url: str | None = None,
        timeout: float | None = None,
        verify_ssl: bool | None = None,
        config: MTNCloudConfig | None = None,
        *,
        token_file: str | Path | None = None,
    ) -> None:
        """
        Initialize the MTN Cloud client.

        Args:
            token: API access token
            token_file: Path to a file containing one bearer token
            username: Username for authentication
            password: Password for authentication
            url: API base URL (default: https://console.cloud.mtn.ng)
            timeout: Request timeout in seconds
            verify_ssl: Verify SSL certificates. When omitted, configuration and
                environment settings are respected.
            config: Full configuration object (overrides other args)
        """
        if config:
            self._config = config
        else:
            config_kwargs: dict[str, Any] = {}

            if token_file is not None:
                config_kwargs["token_file"] = token_file
            if token is not None:
                config_kwargs["token"] = token
            if username is not None:
                config_kwargs["username"] = username
            if password is not None:
                config_kwargs["password"] = password
            if url is not None:
                config_kwargs["url"] = url
            if timeout is not None:
                config_kwargs["timeout"] = timeout
            if verify_ssl is not None:
                config_kwargs["verify_ssl"] = verify_ssl

            self._config = MTNCloudConfig(**config_kwargs)

        self._http = HTTPClient(self._config)

        self._catalog: CatalogResource | None = None
        self._catalog_orders: CatalogOrderResource | None = None
        self._apps: AppsResource | None = None
        self._kubernetes: KubernetesResource | None = None
        self._budgets: BudgetsResource | None = None
        self._environments: EnvironmentsResource | None = None
        self._scale_thresholds: ScaleThresholdsResource | None = None
        self._wiki_pages: WikiPagesResource | None = None
        self._tasks: TasksResource | None = None
        self._workflows: WorkflowsResource | None = None
        self._execute_schedules: ExecuteSchedulesResource | None = None
        self._jobs: JobsResource | None = None
        self._monitoring_checks: MonitoringChecksResource | None = None
        self._monitoring_groups: MonitoringGroupsResource | None = None
        self._monitoring_alerts: MonitoringAlertsResource | None = None
        self._contacts: ContactsResource | None = None
        self._users: UsersResource | None = None
        self._user_groups: UserGroupsResource | None = None
        self._roles: RolesResource | None = None
        self._key_pairs: KeyPairsResource | None = None
        self._credentials: CredentialsResource | None = None
        self._cypher: CypherResource | None = None
        self._ip_pools: IPPoolsResource | None = None
        self._network_domains: NetworkDomainsResource | None = None
        self._network_peerings: NetworkPeeringsResource | None = None
        self._ssl_certificates: SSLCertificatesResource | None = None
        self._storage_servers: StorageServersResource | None = None
        self._volume_types: VolumeTypesResource | None = None
        self._volumes: VolumesResource | None = None
        self._datastores: DatastoresResource | None = None
        self._power_schedules: PowerSchedulesResource | None = None
        self._load_balancers: LoadBalancersResource | None = None
        self._audits: AuditsResource | None = None
        self._exposure: ExposureResource | None = None
        self._recovery: RecoveryResource | None = None
        self._placements: PlacementsResource | None = None
        self._mos: MOSResource | None = None
        self._instances: InstancesResource | None = None
        self._instance_types: InstanceTypesResource | None = None
        self._networks: NetworksResource | None = None
        self._routers: RoutersResource | None = None
        self._clouds: CloudsResource | None = None
        self._projects: ProjectsResource | None = None
        self._groups: GroupsResource | None = None
        self._plans: PlansResource | None = None
        self._storage_buckets: StorageBucketsResource | None = None
        self._archive_buckets: ArchiveBucketsResource | None = None
        self._security_groups: SecurityGroupsResource | None = None
        self._backups: BackupsResource | None = None
        self._virtual_images: VirtualImagesResource | None = None

    @property
    def instances(self) -> InstancesResource:
        """
        Access the instances resource manager.

        Example:
            # List instances
            instances = cloud.instances.list()

            # Create instance
            instance = cloud.instances.create(...)

            # Get instance
            instance = cloud.instances.get(123)
        """
        if self._instances is None:
            self._instances = InstancesResource(self._http)
        return self._instances

    @property
    def instance_types(self) -> InstanceTypesResource:
        """
        Access the instance types resource manager.

        Instance types define the OS or application templates available
        for provisioning on MTN Cloud.

        Example:
            # List all instance types
            instance_types = cloud.instance_types.list()

            # List OS types only
            os_types = cloud.instance_types.list_os()

            # Get by code
            centos = cloud.instance_types.get_by_code("MTN-CS10")
            print(f"Layout ID: {centos.default_layout_id}")
        """
        if self._instance_types is None:
            self._instance_types = InstanceTypesResource(self._http)
        return self._instance_types

    @property
    def networks(self) -> NetworksResource:
        """
        Access the networks resource manager.

        Example:
            # List networks
            networks = cloud.networks.list()

            # Get network
            network = cloud.networks.get(123)
        """
        if self._networks is None:
            self._networks = NetworksResource(self._http)
        return self._networks

    @property
    def routers(self) -> RoutersResource:
        """Access MTN router discovery, creation, deletion, and readiness checks."""
        if self._routers is None:
            self._routers = RoutersResource(self._http)
        return self._routers

    @property
    def projects(self) -> ProjectsResource:
        """Discover available projects in a group and cloud."""
        if self._projects is None:
            self._projects = ProjectsResource(self._http)
        return self._projects

    @property
    def groups(self) -> GroupsResource:
        """
        Access the groups resource manager.

        Example:
            # List groups
            groups = cloud.groups.list()

            # Get group
            group = cloud.groups.get(1)
        """
        if self._groups is None:
            self._groups = GroupsResource(self._http)
        return self._groups

    @property
    def clouds(self) -> CloudsResource:
        """
        Access the clouds (zones) resource manager.

        Example:
            clouds = cloud.clouds.list_openstack()
        """
        if self._clouds is None:
            self._clouds = CloudsResource(self._http)
        return self._clouds

    @property
    def plans(self) -> PlansResource:
        """
        Access the service plans resource manager.

        Example:
            # List plans
            plans = cloud.plans.list()

            # Get plan
            plan = cloud.plans.get(6923)
        """
        if self._plans is None:
            self._plans = PlansResource(self._http)
        return self._plans

    @property
    def storage_buckets(self) -> StorageBucketsResource:
        """
        Access the storage buckets resource manager.

        Example:
            storage_buckets = cloud.storage_buckets.list()
            bucket = cloud.storage_buckets.create_s3(
                name="my-s3-store",
                bucket_name="my-objects",
                access_key="AKIA...",
                secret_key="...",
                endpoint="https://s3.example.com",
            )
        """
        if self._storage_buckets is None:
            self._storage_buckets = StorageBucketsResource(self._http)
        return self._storage_buckets

    @property
    def archive_buckets(self) -> ArchiveBucketsResource:
        """
        Access the archive buckets resource manager.

        Example:
            archive_buckets = cloud.archive_buckets.list()
            files = cloud.archive_buckets.list_files(
                bucket_name="my-archive",
                remote_path="/",
            )
        """
        if self._archive_buckets is None:
            self._archive_buckets = ArchiveBucketsResource(self._http)
        return self._archive_buckets

    @property
    def security_groups(self) -> SecurityGroupsResource:
        """
        Access the security groups resource manager.

        Security groups are the firewall layer for instances. Create and
        configure a security group before provisioning an instance.

        Example:
            sg = cloud.security_groups.create(name="web-servers")
            cloud.security_groups.create_rule(
                sg.id,
                name="allow-ssh",
                direction="ingress",
                protocol="tcp",
                destination_port_range="22",
            )
        """
        if self._security_groups is None:
            self._security_groups = SecurityGroupsResource(self._http)
        return self._security_groups

    @property
    def backups(self) -> BackupsResource:
        """
        Access the backups resource manager.

        Example:
            for backup in cloud.backups.list():
                print(f"{backup.name}: {backup.last_run}")

            jobs = cloud.backups.list_jobs()
        """
        if self._backups is None:
            self._backups = BackupsResource(self._http)
        return self._backups

    @property
    def virtual_images(self) -> VirtualImagesResource:
        """
        Access the virtual images resource manager.

        Example:
            images = cloud.virtual_images.list()
            ubuntu = cloud.virtual_images.get_by_name("Ubuntu 22.04")
        """
        if self._virtual_images is None:
            self._virtual_images = VirtualImagesResource(self._http)
        return self._virtual_images

    @property
    def catalog(self) -> CatalogResource:
        """Access the catalog manager."""
        if self._catalog is None:
            self._catalog = CatalogResource(self._http)
        return self._catalog

    @property
    def catalog_orders(self) -> CatalogOrderResource:
        """Access the catalog orders manager."""
        if self._catalog_orders is None:
            self._catalog_orders = CatalogOrderResource(self._http)
        return self._catalog_orders

    @property
    def apps(self) -> AppsResource:
        """Access the apps manager."""
        if self._apps is None:
            self._apps = AppsResource(self._http)
        return self._apps

    @property
    def kubernetes(self) -> KubernetesResource:
        """Access the kubernetes manager."""
        if self._kubernetes is None:
            self._kubernetes = KubernetesResource(self._http)
        return self._kubernetes

    @property
    def budgets(self) -> BudgetsResource:
        """Access the budgets manager."""
        if self._budgets is None:
            self._budgets = BudgetsResource(self._http)
        return self._budgets

    @property
    def environments(self) -> EnvironmentsResource:
        """Access the environments manager."""
        if self._environments is None:
            self._environments = EnvironmentsResource(self._http)
        return self._environments

    @property
    def scale_thresholds(self) -> ScaleThresholdsResource:
        """Access the scale thresholds manager."""
        if self._scale_thresholds is None:
            self._scale_thresholds = ScaleThresholdsResource(self._http)
        return self._scale_thresholds

    @property
    def wiki_pages(self) -> WikiPagesResource:
        """Access the wiki pages manager."""
        if self._wiki_pages is None:
            self._wiki_pages = WikiPagesResource(self._http)
        return self._wiki_pages

    @property
    def tasks(self) -> TasksResource:
        """Access the tasks manager."""
        if self._tasks is None:
            self._tasks = TasksResource(self._http)
        return self._tasks

    @property
    def workflows(self) -> WorkflowsResource:
        """Access the workflows manager."""
        if self._workflows is None:
            self._workflows = WorkflowsResource(self._http)
        return self._workflows

    @property
    def execute_schedules(self) -> ExecuteSchedulesResource:
        """Access the execute schedules manager."""
        if self._execute_schedules is None:
            self._execute_schedules = ExecuteSchedulesResource(self._http)
        return self._execute_schedules

    @property
    def jobs(self) -> JobsResource:
        """Access the jobs manager."""
        if self._jobs is None:
            self._jobs = JobsResource(self._http)
        return self._jobs

    @property
    def monitoring_checks(self) -> MonitoringChecksResource:
        """Access the monitoring checks manager."""
        if self._monitoring_checks is None:
            self._monitoring_checks = MonitoringChecksResource(self._http)
        return self._monitoring_checks

    @property
    def monitoring_groups(self) -> MonitoringGroupsResource:
        """Access the monitoring groups manager."""
        if self._monitoring_groups is None:
            self._monitoring_groups = MonitoringGroupsResource(self._http)
        return self._monitoring_groups

    @property
    def monitoring_alerts(self) -> MonitoringAlertsResource:
        """Access the monitoring alerts manager."""
        if self._monitoring_alerts is None:
            self._monitoring_alerts = MonitoringAlertsResource(self._http)
        return self._monitoring_alerts

    @property
    def contacts(self) -> ContactsResource:
        """Access the contacts manager."""
        if self._contacts is None:
            self._contacts = ContactsResource(self._http)
        return self._contacts

    @property
    def users(self) -> UsersResource:
        """Access the users manager."""
        if self._users is None:
            self._users = UsersResource(self._http)
        return self._users

    @property
    def user_groups(self) -> UserGroupsResource:
        """Access the user groups manager."""
        if self._user_groups is None:
            self._user_groups = UserGroupsResource(self._http)
        return self._user_groups

    @property
    def roles(self) -> RolesResource:
        """Access the roles manager."""
        if self._roles is None:
            self._roles = RolesResource(self._http)
        return self._roles

    @property
    def key_pairs(self) -> KeyPairsResource:
        """Access the key pairs manager."""
        if self._key_pairs is None:
            self._key_pairs = KeyPairsResource(self._http)
        return self._key_pairs

    @property
    def credentials(self) -> CredentialsResource:
        """Access the credentials manager."""
        if self._credentials is None:
            self._credentials = CredentialsResource(self._http)
        return self._credentials

    @property
    def cypher(self) -> CypherResource:
        """Access the cypher manager."""
        if self._cypher is None:
            self._cypher = CypherResource(self._http)
        return self._cypher

    @property
    def ip_pools(self) -> IPPoolsResource:
        """Access the ip pools manager."""
        if self._ip_pools is None:
            self._ip_pools = IPPoolsResource(self._http)
        return self._ip_pools

    @property
    def network_domains(self) -> NetworkDomainsResource:
        """Access the network domains manager."""
        if self._network_domains is None:
            self._network_domains = NetworkDomainsResource(self._http)
        return self._network_domains

    @property
    def network_peerings(self) -> NetworkPeeringsResource:
        """Access the network peerings manager."""
        if self._network_peerings is None:
            self._network_peerings = NetworkPeeringsResource(self._http)
        return self._network_peerings

    @property
    def ssl_certificates(self) -> SSLCertificatesResource:
        """Access the ssl certificates manager."""
        if self._ssl_certificates is None:
            self._ssl_certificates = SSLCertificatesResource(self._http)
        return self._ssl_certificates

    @property
    def storage_servers(self) -> StorageServersResource:
        """Access the storage servers manager."""
        if self._storage_servers is None:
            self._storage_servers = StorageServersResource(self._http)
        return self._storage_servers

    @property
    def volume_types(self) -> VolumeTypesResource:
        """Access the volume types manager."""
        if self._volume_types is None:
            self._volume_types = VolumeTypesResource(self._http)
        return self._volume_types

    @property
    def volumes(self) -> VolumesResource:
        """Access the volumes manager."""
        if self._volumes is None:
            self._volumes = VolumesResource(self._http)
        return self._volumes

    @property
    def datastores(self) -> DatastoresResource:
        """Access the datastores manager."""
        if self._datastores is None:
            self._datastores = DatastoresResource(self._http)
        return self._datastores

    @property
    def power_schedules(self) -> PowerSchedulesResource:
        """Access the power schedules manager."""
        if self._power_schedules is None:
            self._power_schedules = PowerSchedulesResource(self._http)
        return self._power_schedules

    @property
    def load_balancers(self) -> LoadBalancersResource:
        """Access the load balancers manager."""
        if self._load_balancers is None:
            self._load_balancers = LoadBalancersResource(self._http)
        return self._load_balancers

    @property
    def audits(self) -> AuditsResource:
        """Access the audits manager."""
        if self._audits is None:
            self._audits = AuditsResource(self._http)
        return self._audits

    @property
    def exposure(self) -> ExposureResource:
        """Access the exposure manager."""
        if self._exposure is None:
            self._exposure = ExposureResource(self._http)
        return self._exposure

    @property
    def recovery(self) -> RecoveryResource:
        """Access the recovery manager."""
        if self._recovery is None:
            self._recovery = RecoveryResource(self._http)
        return self._recovery

    @property
    def placements(self) -> PlacementsResource:
        """Access the placements manager."""
        if self._placements is None:
            self._placements = PlacementsResource(self._http)
        return self._placements

    @property
    def mos(self) -> MOSResource:
        """Access the mos manager."""
        if self._mos is None:
            self._mos = MOSResource(self._http)
        return self._mos

    def whoami(self) -> User:
        """
        Get the current authenticated user.

        Returns:
            Current user information

        Example:
            user = cloud.whoami()
            print(f"Logged in as: {user.username}")
            print(f"Email: {user.email}")
        """
        response = self._http.get("/whoami")
        user_data = response.get("user", response)
        return User.model_validate(user_data)

    def ping(self) -> bool:
        """
        Check if the API is reachable and authentication is valid.

        Returns:
            True if connection is successful

        Example:
            if cloud.ping():
                print("Connected!")
        """
        try:
            self.whoami()
            return True
        except Exception:
            return False

    @property
    def config(self) -> MTNCloudConfig:
        """Get the current configuration."""
        return self._config

    @property
    def api_url(self) -> str:
        """Get the API URL."""
        return self._config.api_url

    def close(self) -> None:
        """Close the HTTP session."""
        self._http.close()

    def __enter__(self) -> "MTNCloud":
        """Context manager entry."""
        return self

    def __exit__(self, *args: Any) -> None:
        """Context manager exit."""
        self.close()

    def __repr__(self) -> str:
        return f"<MTNCloud url={self._config.url!r}>"
