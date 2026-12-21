"""Preview an instance using read-only discovery. Set MTN_CLOUD_TOKEN first."""

import argparse

from mtn_cloud import MTNCloud


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", required=True)
    parser.add_argument("--cloud-id", type=int)
    parser.add_argument("--project", required=True, help="Exact project name or pool code")
    parser.add_argument("--plan", required=True)
    parser.add_argument("--type", default="MTN-CS10")
    args = parser.parse_args()

    with MTNCloud() as cloud:
        preview = cloud.instances.provision(
            name="sdk-demo-01",
            type=args.type,
            group=args.group,
            cloud_id=args.cloud_id,
            resource_pool=args.project,
            plan=args.plan,
            dry_run=True,
        )
        print(preview)


if __name__ == "__main__":
    main()
