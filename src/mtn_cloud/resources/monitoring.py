"""Manage monitoring checks, groups, notification contacts and alert rules."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import SecretStr

from mtn_cloud.exceptions import MTNCloudError
from mtn_cloud.models.monitoring import Contact, MonitoringAlert, MonitoringCheck, MonitoringGroup
from mtn_cloud.resources._managed import (
    ManagedResource,
    fields,
    positive_id,
    references,
    unique_ids,
)
from mtn_cloud.resources.base import wait_for


class ContactsResource(ManagedResource[Contact]):
    """Notification contacts. Only get_slack_hook exposes an incoming webhook."""

    _path, _item_key, _list_key = "/monitoring/contacts", "contact", "contacts"
    _model, _name = Contact, "contact"
    _sensitive = True

    def get_slack_hook(self, contact_id: int) -> SecretStr | None:
        """Read the webhook separately from contact metadata over verified HTTPS."""
        self._http.require_verified_https()
        data = self._http.get(f"{self._path}/{positive_id(contact_id)}", sensitive=True)
        item = data.get("contact")
        if (
            not isinstance(item, dict)
            or type(item.get("id")) is not int
            or item["id"] != contact_id
        ):
            raise MTNCloudError("Cannot confirm the webhook contact ID.")
        value = item.get("slackHook")
        if value is None or value == "":
            return None
        if not isinstance(value, str):
            raise MTNCloudError("Invalid contact webhook response.")
        return SecretStr(value)

    def create(
        self,
        name: str,
        *,
        email_address: str | None = None,
        sms_address: str | None = None,
        slack_hook: str | SecretStr | None = None,
    ) -> Contact:
        self._http.require_verified_https()
        hook = slack_hook.get_secret_value() if isinstance(slack_hook, SecretStr) else slack_hook
        return self._add(
            fields(
                name=name,
                emailAddress=email_address or None,
                smsAddress=sms_address or None,
                slackHook=hook or None,
            )
        )

    def update(
        self,
        contact_id: int,
        *,
        name: str | None = None,
        email_address: str | None = None,
        sms_address: str | None = None,
        slack_hook: str | SecretStr | None = None,
    ) -> Contact:
        """Pass an empty string to clear a notification channel."""
        self._http.require_verified_https()
        hook = slack_hook.get_secret_value() if isinstance(slack_hook, SecretStr) else slack_hook
        return self._change(
            contact_id,
            fields(name=name, emailAddress=email_address, smsAddress=sms_address, slackHook=hook),
        )


def _check(
    name: str | None,
    description: str | None,
    check_interval: int | None,
    in_uptime: bool | None,
    active: bool | None,
    severity: str | None,
    config: dict[str, Any] | None,
) -> dict[str, Any]:
    if check_interval is not None and (type(check_interval) is not int or check_interval < 60_000):
        raise ValueError("check_interval must be at least 60000 milliseconds.")
    return fields(
        name=name,
        description=description,
        checkInterval=check_interval,
        inUptime=in_uptime,
        active=active,
        severity=severity,
        config=config,
    )


class MonitoringChecksResource(ManagedResource[MonitoringCheck]):
    """Individual checks. Choose when to activate each check explicitly."""

    _path, _item_key, _list_key = "/monitoring/checks", "check", "checks"
    _model, _name = MonitoringCheck, "monitoring check"
    _sensitive = True

    def create(
        self,
        name: str,
        *,
        check_type: str,
        description: str | None = None,
        check_interval: int | None = None,
        in_uptime: bool = False,
        active: bool = False,
        severity: str | None = None,
        config: dict[str, Any] | None = None,
    ) -> MonitoringCheck:
        if not check_type.strip():
            raise ValueError("check_type cannot be blank.")
        self._http.require_verified_https()
        body = _check(
            name, description, check_interval, in_uptime, active, severity, config or None
        )
        body["checkType"] = {"code": check_type}
        return self._add(body)

    def update(
        self,
        check_id: int,
        *,
        name: str | None = None,
        description: str | None = None,
        check_interval: int | None = None,
        in_uptime: bool | None = None,
        active: bool | None = None,
        severity: str | None = None,
        config: dict[str, Any] | None = None,
    ) -> MonitoringCheck:
        self._http.require_verified_https()
        return self._change(
            check_id, _check(name, description, check_interval, in_uptime, active, severity, config)
        )

    def wait_for_run(
        self, check_id: int, *, after: datetime | None, timeout: float = 600, interval: float = 10
    ) -> MonitoringCheck:
        """Wait for a run newer than the previous last_run_date, including failed checks."""
        return wait_for(
            lambda: self.get(check_id),
            lambda check: (
                check.last_run_date is not None
                and (after is None or check.last_run_date > after)
                and bool(check.last_check_status)
            ),
            description=f"a new run of monitoring check {check_id}",
            timeout=timeout,
            interval=interval,
        )


def _group(
    name: str | None,
    description: str | None,
    min_happy: int | None,
    in_uptime: bool | None,
    active: bool | None,
    severity: str | None,
    check_ids: list[int] | None,
) -> dict[str, Any]:
    if min_happy is not None and (type(min_happy) is not int or min_happy < 0):
        raise ValueError("min_happy must be nonnegative.")
    return fields(
        name=name,
        description=description,
        minHappy=min_happy,
        inUptime=in_uptime,
        active=active,
        severity=severity,
        checks=unique_ids(check_ids) if check_ids is not None else None,
    )


class MonitoringGroupsResource(ManagedResource[MonitoringGroup]):
    """Group individual checks under one health threshold."""

    _path, _item_key, _list_key = "/monitoring/groups", "checkGroup", "checkGroups"
    _model, _name = MonitoringGroup, "monitoring group"
    _sensitive = True

    def create(
        self,
        name: str,
        *,
        check_ids: list[int] | None = None,
        min_happy: int | None = None,
        description: str | None = None,
        in_uptime: bool = False,
        active: bool = False,
        severity: str | None = None,
    ) -> MonitoringGroup:
        return self._add(
            _group(name, description, min_happy, in_uptime, active, severity, check_ids)
        )

    def update(
        self,
        group_id: int,
        *,
        name: str | None = None,
        check_ids: list[int] | None = None,
        min_happy: int | None = None,
        description: str | None = None,
        in_uptime: bool | None = None,
        active: bool | None = None,
        severity: str | None = None,
    ) -> MonitoringGroup:
        return self._change(
            group_id, _group(name, description, min_happy, in_uptime, active, severity, check_ids)
        )


def _alert(
    name: str | None,
    min_severity: str | None,
    all_checks: bool | None,
    check_ids: list[int] | None,
    group_ids: list[int] | None,
    app_ids: list[int] | None,
    contact_ids: list[int] | None,
) -> dict[str, Any]:
    if all_checks and (check_ids or group_ids or app_ids):
        raise ValueError("Choose all_checks or explicit checks, groups and apps.")
    return fields(
        name=name,
        minSeverity=min_severity,
        allChecks=all_checks,
        checks=unique_ids(check_ids) if check_ids is not None else None,
        groups=unique_ids(group_ids) if group_ids is not None else None,
        apps=unique_ids(app_ids) if app_ids is not None else None,
        contacts=references(contact_ids),
    )


class MonitoringAlertsResource(ManagedResource[MonitoringAlert]):
    """Alert rules. Contacts are never inferred from a monitoring group."""

    _path, _item_key, _list_key = "/monitoring/alerts", "alert", "alerts"
    _model, _name = MonitoringAlert, "monitoring alert"
    _sensitive = True

    def create(
        self,
        name: str,
        *,
        min_severity: str | None = None,
        all_checks: bool = False,
        check_ids: list[int] | None = None,
        group_ids: list[int] | None = None,
        app_ids: list[int] | None = None,
        contact_ids: list[int] | None = None,
    ) -> MonitoringAlert:
        return self._add(
            _alert(name, min_severity, all_checks, check_ids, group_ids, app_ids, contact_ids)
        )

    def update(
        self,
        alert_id: int,
        *,
        name: str | None = None,
        min_severity: str | None = None,
        all_checks: bool | None = None,
        check_ids: list[int] | None = None,
        group_ids: list[int] | None = None,
        app_ids: list[int] | None = None,
        contact_ids: list[int] | None = None,
    ) -> MonitoringAlert:
        """Each supplied list replaces that membership. Use [] to clear it."""
        return self._change(
            alert_id,
            _alert(name, min_severity, all_checks, check_ids, group_ids, app_ids, contact_ids),
        )
