"""Live catalog forms. Keep server defaults, submitted values and task output private."""

from __future__ import annotations

import re
from typing import Any

from pydantic import SecretStr

from mtn_cloud._sensitive import is_sensitive_key
from mtn_cloud.exceptions import MTNCloudError
from mtn_cloud.http import HTTPClient
from mtn_cloud.models.catalog import CatalogField, CatalogOption

_CHOICES = {"select", "radio"}
_PLACEMENT = {"group", "cloud", "resourcePool"}


def _matches(condition: str | None, values: dict[str, Any]) -> bool:
    """Evaluate MTN visibility and requiredness predicates without executing form code."""
    if not condition:
        return True
    expr = condition.removeprefix("matchAll::")
    parts = expr.split(",") if "(" in expr else re.split("[,|]", expr)
    matched = []
    for part in parts:
        key, sep, expected = part.strip().partition(":")
        if not key or any(c in key for c in "|()") or ":" in expected:
            raise ValueError("Unsupported catalog field condition.")
        value = values.get(key)
        if sep:
            expected = expected.strip("^$'")
            if expected.startswith("(") and expected.endswith(")"):
                expected = expected[1:-1]
            if not expected or "(" in expected or ")" in expected:
                raise ValueError("Unsupported catalog choice condition.")
            matched.append(value is not None and str(value).lower() in expected.lower().split("|"))
        else:
            matched.append(bool(value) and str(value).lower() not in {"off", "false", "no", "0"})
    return all(matched) if expr != condition else any(matched)


def _normalize(field: CatalogField, value: Any) -> Any:
    if isinstance(value, SecretStr):
        if field.type != "password":
            raise ValueError("Expected a password field. The catalog schema changed.")
        text = value.get_secret_value()
        if not text.strip():
            raise ValueError("A nonempty password is required.")
    elif field.type == "password":
        raise ValueError("Only explicit password inputs may populate credential fields.")
    elif field.type == "checkbox":
        flag = str(value).lower()
        if flag in {"on", "true", "yes", "1"}:
            return "on"
        if flag in {"off", "false", "no", "0"}:
            return "off"
        raise ValueError(f"Invalid checkbox value for {field.name}.")
    elif field.type in {"number", "byteSize"}:
        if not re.fullmatch("[+-]?[0-9]+", str(value)):
            raise ValueError(f"Expected an integer for {field.name}.")
        number = int(value)
        if (field.minimum is not None and number < field.minimum) or (
            field.maximum is not None and number > field.maximum
        ):
            raise ValueError(f"Value outside the permitted range for {field.name}.")
        return number
    elif field.type in {"text", "textarea"}:
        if not isinstance(value, str):
            raise ValueError(f"Expected text for {field.name}.")
        text = value
    else:
        return value
    if field.verify_pattern:
        try:
            if not re.search(field.verify_pattern, text):
                raise ValueError(f"Input does not match the pattern for {field.name}.")
        except re.error:
            raise ValueError(f"Unsupported validation pattern for {field.name}.") from None
    return value


def _query_value(params: dict[str, str], key: str, value: Any) -> None:
    if (
        not value
        or "." in key
        or key in {"catalogItemTypeId", "optionTypeId"}
        or is_sensitive_key(key)
        or isinstance(value, SecretStr)
    ):
        raise ValueError("Expected a nonempty, nonsecret catalog option dependency.")
    params[key] = params[f"config.customOptions.{key}"] = str(value)


class CatalogForm:
    """One snapshot of a product schema and the allowed nonsecret defaults."""

    def __init__(self, http: HTTPClient, item_id: int) -> None:
        if type(item_id) is not int or item_id < 1:
            raise ValueError("A positive catalog item ID is required.")
        self.http = http
        self.item_id = item_id
        detail = http.get(f"/catalog/types/{item_id}", sensitive=True).get("catalogItemType")
        if not isinstance(detail, dict) or detail.get("id") != item_id:
            raise MTNCloudError("Catalog schema does not match the selected product.")
        form = detail.get("form") or {}
        self.fields: dict[str, CatalogField] = {}
        self.defaults: dict[str, Any] = {}
        rows = [*(detail.get("optionTypes") or []), *(form.get("options") or [])]
        for group in form.get("fieldGroups") or []:
            rows.extend(group.get("options") or [])
        for row in rows:
            if not row.get("fieldName"):
                continue
            # Do not let validation errors expose arbitrary form configuration.
            try:
                field = CatalogField.model_validate(row)
            except ValueError:
                raise MTNCloudError("Malformed catalog field metadata.") from None
            if field.name in self.fields:
                raise ValueError(f"Duplicate catalog field {field.name}.")
            self.fields[field.name] = field
            default = row.get("defaultValue")
            if field.type != "password" and not is_sensitive_key(field.name):
                if isinstance(default, (str, int, float)) and str(default).strip():
                    self.defaults[field.name] = default
                elif field.type == "checkbox":
                    self.defaults[field.name] = False

    def options(
        self, key: str, *, placement: dict[str, str], dependencies: dict[str, Any]
    ) -> list[CatalogOption]:
        field = self.fields.get(key)
        if not field or field.type not in _CHOICES or not field.id or field.id < 1:
            raise ValueError(f"Expected a select or radio field for {key}.")
        query = dict(placement)
        if "resourcepool" in query:
            query["config.customOptions.resourcepool"] = query["resourcepool"]
        elif field.depends_on == "resourcepool":
            raise ValueError(f"The {key} field requires a project.")
        for name, value in dependencies.items():
            dep = self.fields.get(name)
            if not dep or key == name:
                raise ValueError("Expected another field of this catalog product.")
            if dep.type == "typeahead" and isinstance(value, list):
                if not value or not all(type(i) is int and i > 0 for i in value):
                    raise ValueError("Expected a list of positive IDs.")
                value = ",".join(map(str, value))
            elif dep.type not in _CHOICES | {"checkbox"} or not isinstance(value, (str, int)):
                raise ValueError("Only declared choices can be passed as option dependencies.")
            _query_value(query, name, value)
        query.update(catalogItemTypeId=str(self.item_id), optionTypeId=str(field.id))
        rows = self.http.get("/options/list", params=query, sensitive=True).get("data")
        if not isinstance(rows, list):
            raise MTNCloudError(f"Missing option list for {key}.")
        options = []
        for row in rows:
            value = row.get("value") if isinstance(row, dict) else None
            if not isinstance(value, (str, int, float)):
                raise MTNCloudError(f"Missing or invalid option value for {key}.")
            if isinstance(value, bool):
                value = str(value).lower()
            options.append(CatalogOption(name=row.get("name") or "", value=str(value)))
        return options

    def validate(
        self,
        inputs: dict[str, Any],
        *,
        selectors: set[str] | None = None,
        dependencies: dict[str, str] | None = None,
        forbidden_defaults: set[str] | None = None,
    ) -> dict[str, Any]:
        """Resolve active defaults independently of display order, then validate choices."""
        values: dict[str, Any] = {}
        for key, value in inputs.items():
            field = self.fields.get(key)
            if not field or field.hidden or field.locked:
                raise ValueError(f"Unknown, hidden or locked catalog field {key}.")
            if selectors and key in selectors and field.type != "select":
                raise ValueError(f"Missing catalog selector {key}.")
            values[key] = _normalize(field, value)

        while True:
            missing = {
                key: default
                for key, default in self.defaults.items()
                if key not in values and _matches(self.fields[key].visible_on, values)
            }
            if not missing:
                break
            for key, value in missing.items():
                if forbidden_defaults and key in forbidden_defaults:
                    raise ValueError(f"Unexpected catalog default for {key}.")
                values[key] = _normalize(self.fields[key], value)

        placement = {
            key: str(value) for key, value in values.items() if self.fields[key].type in _PLACEMENT
        }
        for key, field in self.fields.items():
            if not _matches(field.visible_on, values):
                if key in values:
                    raise ValueError(f"Catalog field {key} is inactive for these options.")
                continue
            value = values.get(key)
            if value is None or value == "" or value == []:
                if (
                    field.required
                    or field.no_blank
                    or (field.require_on and _matches(field.require_on, values))
                ):
                    raise ValueError(f"Missing required catalog field {key}.")
                continue
            if field.type not in _CHOICES:
                continue
            dependency = (dependencies or {}).get(key) or (field.depends_on or "").split(":")[0]
            deps = {}
            if dependency in values and dependency not in placement:
                deps[dependency] = values[dependency]
            options = self.options(key, placement=placement, dependencies=deps)
            by_name = selectors and key in selectors
            matches = [
                o for o in options if o.value == str(value) or (by_name and o.name == str(value))
            ]
            if len({o.value for o in matches}) != 1 or not matches[0].value:
                raise ValueError(f"Unavailable or ambiguous catalog option for {key}.")
            if by_name:
                selected = matches[0].value
                if key in {"plan", "master_plan", "worker_plan"}:
                    if not selected.isdecimal() or int(selected) < 1:
                        raise ValueError("Expected a numeric catalog plan ID.")
                    if key == "master_plan" and any(o.name.startswith("G1S") for o in matches):
                        raise ValueError("Kubernetes control planes require at least G2S2.")
                    values[key] = int(selected)
                else:
                    values[key] = selected
        return values
