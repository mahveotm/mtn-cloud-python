"""Report visible projects and VM membership with read-only requests."""

import argparse
from collections import Counter

from mtn_cloud import MTNCloud


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--group", help="Exact group name")
    group.add_argument("--group-id", type=int)
    parser.add_argument("--cloud-id", type=int, help="Required for multi-cloud groups")
    args = parser.parse_args()

    with MTNCloud() as cloud:
        projects = cloud.projects.list(
            group=args.group if args.group is not None else args.group_id, cloud_id=args.cloud_id
        )
        if not projects:
            print("No projects visible in this group and cloud.")
            return

        site, zone = projects[0].group_id, projects[0].cloud_id
        counts: Counter[int] = Counter()
        unknown = 0
        visible = {project.id for project in projects}
        for vm in cloud.instances.iter_all(group_id=site, cloud_id=zone):
            if vm.group_id not in (None, site) or vm.cloud_id not in (None, zone):
                continue
            if vm.project_id is None or vm.project_id not in visible:
                unknown += 1
            else:
                counts[vm.project_id] += 1

        print(f"Group {site}, cloud {zone}")
        for project in projects:
            print(project.code, project.name, "confirmed VMs", counts[project.id])
        print("VMs with unconfirmed project membership", unknown)


if __name__ == "__main__":
    main()
