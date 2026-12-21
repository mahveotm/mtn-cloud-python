# Monitoring and notifications

`cloud.monitoring_checks`, `cloud.monitoring_groups`, `cloud.contacts` and
`cloud.monitoring_alerts` support `list()`, `iter_all()`, `get(id)`,
`get_by_name(name)`, `create()`, `update(id, ...)` and `delete(id)`.
Deletion reports acceptance.

## Observe a new check run

This example creates a disabled check, then activates it. Use a URL that
you are authorized to monitor. The example sends no alert notifications.

```python
checks = cloud.monitoring_checks
check = checks.create(
    "api-health",
    check_type="webGetCheck",
    config={"webUrl": health_url},
    check_interval=120_000,
)
previous = checks.get(check.id)
checks.update(check.id, active=True)
observed = checks.wait_for_run(check.id, after=previous.last_run_date)
print(observed.last_check_status, observed.last_run_date)
```

`check_interval` uses milliseconds, with a minimum of 60,000.
`wait_for_run(id, after=..., timeout=600, interval=10)` uses seconds and
returns a new result even if the check failed. Check type is immutable.
Keep a separate copy of the per-type `config` because it may contain
credentials and is omitted from responses. Checks and groups default to
`active=False` and `in_uptime=False`.

## Groups and delivery

- `monitoring_groups.create(name, check_ids=[...], min_happy=1)` sets the
  minimum healthy count. Both groups and checks accept a `severity`.
- `contacts.create(name, email_address=...)` also accepts `sms_address`
  and `slack_hook`. Pass an empty string on update to clear a channel.
  Contact records omit webhook URLs. To retrieve one over verified HTTPS,
  call `contacts.get_slack_hook(contact_id)`. This returns a `SecretStr`
  or `None` when MTN returns no hook.
- `monitoring_alerts.create(name, group_ids=[...], contact_ids=[...], min_severity="critical")`
  can send real notifications. Supply `check_ids`, `group_ids` and
  `app_ids` to select individual monitors or `all_checks=True` for all.
- An explicit membership list replaces existing IDs. Pass `[]` to
  clear a list. MTN may omit membership on read. Confirm delivery
  independently with the intended recipients.
