# Instance exposure

`cloud.exposure.review` compares the visible configuration of an existing VM against an explicit list of approved flows. It verifies the authenticated tenant, the VM's project and cloud, the firewall flag, and attached security groups including the project default. It reads the console inventory without submitting catalog workflows or changing rules.

```python
from mtn_cloud import MTNCloud

with MTNCloud() as cloud:
    review = cloud.exposure.review(
        8123,
        project_id=201,
        forbid_public_ip=True,
        permitted_ingress=[
            {"protocol": "tcp", "ports": "5432", "cidr": "10.44.8.0/24"}
        ],
        permitted_egress=[
            {"protocol": "tcp", "ports": "443", "cidr": "10.44.20.15/32"}
        ],
    )
    if not review.complete or review.violations:
        print(review.unresolved, review.violations)
        raise RuntimeError("Review the VM's exposure before promotion")
```

Pass `tenant_id` to require a particular tenant. Each approval can be a dictionary or an `ExposurePermit` model. Omit a direction to approve no flows in that direction. Use a canonical IPv4 or IPv6 network, and specify one destination port or an inclusive range such as `"8000-8010"` for TCP or UDP. Omit ports for `icmp` and `any`. Each rule must fit wholly inside a single approval.

`unexpected_permits` lists rules exceeding those approvals. `violations` also reports a disabled firewall or a public address when forbidden. Unreadable groups, unsupported peer-group rules, missing address evidence and uncertain synchronization appear in `unresolved`. A complete review can still contain violations. Verify routing, guest firewall settings and actual traffic separately.
