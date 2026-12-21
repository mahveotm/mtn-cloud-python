"""Public resource manager exports for MTN Cloud API endpoints."""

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
from mtn_cloud.resources.base import BaseResource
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
from mtn_cloud.resources.mos import MOSResource, MOSSession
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

__all__ = [
    "BaseResource",
    "InstancesResource",
    "InstanceTypesResource",
    "NetworksResource",
    "RoutersResource",
    "GroupsResource",
    "ProjectsResource",
    "CloudsResource",
    "PlansResource",
    "StorageBucketsResource",
    "ArchiveBucketsResource",
    "SecurityGroupsResource",
    "BackupsResource",
    "VirtualImagesResource",
    "CatalogResource",
    "CatalogOrderResource",
    "AppsResource",
    "KubernetesResource",
    "BudgetsResource",
    "EnvironmentsResource",
    "ScaleThresholdsResource",
    "WikiPagesResource",
    "TasksResource",
    "WorkflowsResource",
    "ExecuteSchedulesResource",
    "JobsResource",
    "MonitoringChecksResource",
    "MonitoringGroupsResource",
    "MonitoringAlertsResource",
    "ContactsResource",
    "UsersResource",
    "UserGroupsResource",
    "RolesResource",
    "KeyPairsResource",
    "CredentialsResource",
    "CypherResource",
    "IPPoolsResource",
    "NetworkDomainsResource",
    "NetworkPeeringsResource",
    "SSLCertificatesResource",
    "StorageServersResource",
    "VolumeTypesResource",
    "VolumesResource",
    "DatastoresResource",
    "PowerSchedulesResource",
    "LoadBalancersResource",
    "AuditsResource",
    "ExposureResource",
    "RecoveryResource",
    "PlacementsResource",
    "MOSResource",
    "MOSSession",
]
