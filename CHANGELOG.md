# Changelog

All notable changes to the MTN Cloud Python SDK are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

This changelog covers published releases from 0.3.1 onward. See the
[PyPI release history](https://pypi.org/project/mtn-cloud/#history) for older versions.

## [Unreleased]

## [0.5.2] - 2026-12-24

### Fixed

- Volume, snapshot and MOS bucket operations now reject zero, negative or non-finite timeouts before sending a request that changes cloud resources. Previously, a change could take effect even when the SDK raised `ValueError`.

### Changed

- Expanded SDK tests and added separate CI minimums of 90% statement coverage and 80% branch coverage. The mandatory macOS jobs now run on Python 3.10 and 3.15.
- Maintainers can now publish to PyPI manually from `main` or a matching version tag.

## [0.5.1] - 2026-12-21

### Changed

- Package verification now reports the selected Git ref, the required version tag and how to start a new publishing run. Production still requires an exact tag match.
- Documented manual TestPyPI and PyPI publishing, clarified SDK configuration defaults and added the signed recovery record format.

## [0.5.0] - 2026-12-21

### Added

- Rotating token files, client placement defaults, merged labels and tags, and configuration for pinned placement files and VM recovery policies.
- Tenant-scoped plan and instance discovery, exact inventory filters, confirmed snapshot restore and digest-checked MOS file uploads.
- Read-only project discovery with `cloud.projects`, project-scoped instance and network lookups, and a project inventory example.
- Explicit primary and secondary VM networks, plan-sized disks, agent observation, floating addresses, power schedules and attachment updates.
- IP pools, network domains, router updates, peering, cloud firewall rules, load balancers and TLS certificates.
- Catalog discovery, previews and receipts for ten services, application membership, database checks and Kubernetes maintenance.
- Workflow automation, jobs, monitoring, contacts, identities, credentials, Cypher secrets, budgets, environments, scale thresholds and wiki pages.
- Block storage, direct MOS sessions, backup job management and signed recovery reviews with optional protection on VM deletion.
- Tenant checks, placement policies, access and activity reviews, and instance exposure reports.

### Changed

- Snapshot operations now check restore inventory and VM state. Creation and deletion wait for confirmation. Rollback reports submission.
- Secret-bearing calls suppress request and response bodies in logs and errors. Storage registration reads omit credentials. Supplying registration keys or replacing the configuration requires a verified HTTPS console.
- Firewall examples specify destination ports. In-place rule updates now warn that MTN may reject them.
- Name and code lookups reject ambiguous matches across pages. Guided provisioning validates project and plan IDs and requires an explicit `cloud_id` for multi-cloud groups.

## [0.4.3] - 2026-12-13

### Added

- Experimental CI coverage for Python 3.16 prereleases on Linux.

### Changed

- Raised the minimum runtime dependencies to Requests 2.34.2, Pydantic 2.14.4,
  pydantic-settings 2.15.0, typing-extensions 4.16.0, and urllib3 2.8.0.
  Updated build, development, and documentation dependencies as well.

## [0.4.2] - 2026-11-01

The Git tag points to source declaring 0.4.1. The version bump is in
commit `e8775e0` immediately after the tag.

### Added

- `cloud.routers.list_external_networks()` and `get_external_network()` for
  discovering available router gateways by group and resource-pool name, with
  unambiguous cloud selection and typed names/IDs.

### Fixed

- Instance addresses fall back to embedded VM details when the API omits
  top-level private and floating IP fields, without additional HTTP requests.

- Subnet discovery rejects responses containing subnets without the requested
  parent network, preventing accidental attachment of unrelated subnets.

- Router examples use the scoped external-network options endpoint instead of
  ordinary network lookup. The runnable example supports explicit cleanup after
  validation and checks backend readiness and network attachments.

## [0.4.1] - 2026-10-28

### Added

- Python 3.14 and 3.15 support, with both versions included in CI on Linux,
  macOS, and Windows.
- This changelog for tracking user-facing changes between releases.

## [0.4.0] - 2026-10-28

### Added

- `cloud.routers` for listing and inspecting routers, creating and deleting MTN
  routers, and waiting for provisioning or deletion to finish.
- Typed router models and creation inputs for groups, clouds, resource pools,
  public networks, and internal subnets. The MTN router type is selected
  automatically.
- Router IDs in post-create read errors, provisioning failure errors, and polling
  timeouts so callers can inspect or clean up affected routers.
- A router example and networking guide that discover existing network and subnet
  IDs instead of hardcoding them.

### Fixed

- Network lookup by name now checks exact matches across pages and raises
  `ValueError` for ambiguous names instead of silently choosing the first match.

## [0.3.4] - 2026-10-08

### Changed

- Added an MTN Cloud pricing link to the README and corrected a configuration
  module docstring. No runtime behavior changes.

## [0.3.3] - 2026-08-28

### Changed

- Tokens and passwords are stored as masked `SecretStr` values. Use
  `config.get_token_value()` and `config.get_password_value()` when raw credentials
  are explicitly needed.
- Custom user agents preserve the SDK identity required by the MTN API edge.

### Fixed

- Secrets are redacted from debug logs and API error response payloads.
- Automatic status retries are limited to `GET`, `HEAD`, and `OPTIONS`, avoiding
  replay of mutating requests. Retry handling supports numeric and HTTP-date
  `Retry-After` values.
- Client configuration respects environment settings for TLS verification when
  `verify_ssl` is omitted.

## [0.3.2] - 2026-06-27

### Added

- `cloud.instances.provision()` for creating instances using group, instance-type,
  plan, and resource-pool names, with optional readiness waiting and dry-run output.
- A `py.typed` marker so type checkers can use the SDK's inline annotations.
- Provisioning recipes and a simplified instance-creation example.

## [0.3.1] - 2026-06-27

### Added

- `resource_pool_id` on network creation to place OpenStack networks in the
  selected resource pool.

### Fixed

- API responses containing `null` labels are normalized to empty lists.
- Network-type discovery requests up to 500 entries so OpenStack types beyond
  the default first page can be found.

[Unreleased]: https://github.com/mahveotm/mtn-cloud-python/compare/v0.5.2...HEAD
[0.5.2]: https://github.com/mahveotm/mtn-cloud-python/compare/v0.5.1...v0.5.2
[0.5.1]: https://github.com/mahveotm/mtn-cloud-python/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/mahveotm/mtn-cloud-python/compare/v0.4.3...v0.5.0
[0.4.3]: https://github.com/mahveotm/mtn-cloud-python/compare/v0.4.2...v0.4.3
[0.4.2]: https://github.com/mahveotm/mtn-cloud-python/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/mahveotm/mtn-cloud-python/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/mahveotm/mtn-cloud-python/compare/v0.3.4...v0.4.0
[0.3.4]: https://github.com/mahveotm/mtn-cloud-python/compare/v0.3.3...v0.3.4
[0.3.3]: https://github.com/mahveotm/mtn-cloud-python/compare/77459ec702ab8f7990376fc383447a0a4407c8ec...v0.3.3
[0.3.2]: https://github.com/mahveotm/mtn-cloud-python/compare/v0.3.1...77459ec702ab8f7990376fc383447a0a4407c8ec
[0.3.1]: https://github.com/mahveotm/mtn-cloud-python/compare/v0.3.0...v0.3.1
