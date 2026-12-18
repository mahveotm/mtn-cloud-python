"""Exercise the installed SDK and compare its public contract to a previous installation."""

import inspect
import json
import sys
from enum import Enum
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

from pydantic import BaseModel

import mtn_cloud
from mtn_cloud import MTNCloud, models, resources


def snapshot():
    # Each entry is an existing calling convention that must remain usable.
    api = {}
    for module in (mtn_cloud, models, resources):
        for name in module.__all__:
            obj = getattr(module, name)
            key = f"{module.__name__}.{name}"
            api[key] = type(obj).__name__
            if not inspect.isclass(obj):
                continue
            if issubclass(obj, Enum):
                for member, value in obj.__members__.items():
                    api[f"{key}.{member}"] = repr(value.value)
                continue
            if issubclass(obj, BaseModel):
                for field, info in obj.model_fields.items():
                    api[f"{key}.{field}"] = {
                        "type": str(info.annotation),
                        "alias": str(info.validation_alias),
                        "serialization": info.serialization_alias,
                        "required": info.is_required(),
                    }
            for attr, method in inspect.getmembers(obj):
                # Exclude methods inherited from Pydantic and other libraries.
                if issubclass(obj, BaseModel) and attr not in vars(obj):
                    continue
                if attr.startswith("_") and attr != "__init__":
                    continue
                member = f"{key}.{attr}"
                if isinstance(method, property) and method.fget is not None:
                    api[member] = f"property {inspect.signature(method.fget).return_annotation}"
                elif inspect.isfunction(method) or inspect.ismethod(method):
                    sig = inspect.signature(method)
                    api[member] = f"returns {sig.return_annotation}"
                    for i, param in enumerate(sig.parameters.values()):
                        api[f"{member}({param.name})"] = {
                            "kind": param.kind.name,
                            "position": i
                            if param.kind in (param.POSITIONAL_ONLY, param.POSITIONAL_OR_KEYWORD)
                            else None,
                            "type": str(param.annotation),
                            "required": param.default is param.empty
                            and param.kind not in (param.VAR_POSITIONAL, param.VAR_KEYWORD),
                        }
    return api


def compare(old, new):
    changes = []
    for key, value in old.items():
        if key not in new:
            changes.append(f"removed {key}")
        elif isinstance(value, dict) and (value["required"] and not new[key]["required"]):
            # Making an existing input optional preserves old calls.
            if {**value, "required": False} != new[key]:
                changes.append(f"changed {key}: {value} -> {new[key]}")
        elif value != new[key]:
            changes.append(f"changed {key}: {value} -> {new[key]}")
    for key in new.keys() - old.keys():
        item = new[key]
        parent = key.split("(")[0] if "(" in key else key.rpartition(".")[0]
        if parent in old and isinstance(item, dict) and item["required"]:
            changes.append(f"new required input {key}")
    if changes:
        raise SystemExit("\n".join(sorted(changes)))


if __name__ == "__main__":
    installed = version("mtn-cloud")
    if installed != mtn_cloud.__version__ or (len(sys.argv) > 1 and installed != sys.argv[1]):
        raise SystemExit(f"Unexpected SDK version {installed}")
    if not Path(mtn_cloud.__file__).with_name("py.typed").is_file():
        raise SystemExit("Missing py.typed")
    with patch("mtn_cloud.client.HTTPClient") as http:
        http.return_value.get.return_value = {"instances": [], "meta": {"total": 0}}
        with MTNCloud(token="fixture", url="https://example.invalid") as cloud:
            if cloud.instances.list(max_results=1) != []:
                raise SystemExit("Unexpected inventory result")
    current = snapshot()
    if len(sys.argv) > 2:
        compare(json.loads(Path(sys.argv[2]).read_text()), current)
    print(json.dumps(current, sort_keys=True))
