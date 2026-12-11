"""Compare the catalogue's pins with the live Core API and FastAPI /v2.

Read-only. Prints route paths, parameter names and response field paths, never a
value or a key. Exit 1 when anything differs (without --update).

    venv\\Scripts\\python.exe tools\\catalog_drift.py --env-file E:/connectBot/.env [--update]

What it checks:
  - Core GET routes in E:\\laragon\\www\\routes\\api.php, and each route's allowed
    query parameters (Core answers ?zzprobe=1 with a 400 listing them)
  - FastAPI /v2 GET routes, parameters and their descriptions from /openapi.json
  - the response shape (field path -> JSON type) of every catalogued entry
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv

from src.connectbot.catalog import CATALOG_DIR, CatalogError, load_catalog
from src.connectbot.core_client import CoreClient
from src.connectbot.readonly_http import fill_path
from src.connectbot.v2_client import V2Client

ROUTES_FILE = Path(r"E:\laragon\www\routes\api.php")
_GET_ROUTE = re.compile(r"^\s*\[\s*'GET'\s*,\s*'([^']+)'\s*,\s*\[[^\]]*\]\s*,\s*([^\]]+?)\s*\]", re.M)
_PATH_PARAM = re.compile(r"\{[^}]+\}")
_MAX_ITEMS = 50


def core_get_routes(text: str) -> dict[str, str]:
    routes: dict[str, str] = {}
    for match in _GET_ROUTE.finditer(text):
        routes[match.group(1)] = match.group(2).strip().strip("'")
    return routes


def shape_of(value: Any, prefix: str = "", out: dict[str, set[str]] | None = None) -> dict[str, set[str]]:
    out = out if out is not None else {}
    kind = _kind(value)
    if prefix:
        out.setdefault(prefix, set()).add(kind)
    if isinstance(value, dict):
        for key, child in value.items():
            shape_of(child, f"{prefix}.{key}" if prefix else str(key), out)
    elif isinstance(value, list):
        for item in value[:_MAX_ITEMS]:
            shape_of(item, f"{prefix}[]", out)
    return out


def _kind(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def flatten_shape(shape: dict[str, set[str]]) -> dict[str, str]:
    return {path: "|".join(sorted(kinds)) for path, kinds in sorted(shape.items())}


def _openapi_type(schema: dict[str, Any]) -> tuple[str, list[str] | None]:
    if "anyOf" in schema:
        for option in schema["anyOf"]:
            if option.get("type") != "null":
                return _openapi_type(option)
    kind = schema.get("type", "string")
    if kind not in ("string", "integer", "number", "boolean"):
        kind = "string"
    return kind, schema.get("enum")


def v2_routes(openapi: dict[str, Any]) -> dict[str, dict[str, Any]]:
    routes: dict[str, dict[str, Any]] = {}
    for path, ops in openapi.get("paths", {}).items():
        if not path.startswith("/v2/") or "get" not in ops:
            continue
        params = []
        for p in ops["get"].get("parameters", []):
            if p.get("in") not in ("query", "path"):
                continue
            kind, enum = _openapi_type(p.get("schema", {}))
            item: dict[str, Any] = {"name": p["name"], "in": p["in"], "required": bool(p.get("required")), "type": kind}
            if enum:
                item["enum"] = enum
            if p.get("description"):
                item["description"] = p["description"]
            params.append(item)
        routes[path] = {"params": params}
        # What the endpoint answers: written once in connectFastAPI's descriptions.toml.
        for field, key in (("answers", "x-answers"), ("not_for", "x-not-for"), ("notes", "x-notes")):
            if ops["get"].get(key):
                routes[path][field] = ops["get"][key]
    return routes


def _diff(label: str, old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    lines = [f"{label}: added {k}" for k in sorted(set(new) - set(old))]
    lines += [f"{label}: removed {k}" for k in sorted(set(old) - set(new))]
    lines += [f"{label}: changed {k}" for k in sorted(set(old) & set(new)) if old[k] != new[k]]
    return lines


def _shape_changed(old: dict[str, str], new: dict[str, str]) -> list[str]:
    """Field paths added/removed, and a type change other than to/from null."""
    lines = [f"added {k}" for k in sorted(set(new) - set(old))]
    lines += [f"removed {k}" for k in sorted(set(old) - set(new))]
    for key in sorted(set(old) & set(new)):
        a = set(old[key].split("|")) - {"null"}
        b = set(new[key].split("|")) - {"null"}
        if a and b and a != b:
            lines.append(f"retyped {key}: {old[key]} -> {new[key]}")
    return lines


def _pick(body: Any, dotted: str) -> Any:
    current = body
    for part in re.findall(r"[^.\[\]]+|\[\d+\]", dotted):
        current = current[int(part[1:-1])] if part.startswith("[") else current[part]
    return current


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--update", action="store_true")
    parser.add_argument("--routes-file", default=str(ROUTES_FILE))
    args = parser.parse_args()
    load_dotenv(args.env_file)
    core = CoreClient(
        os.getenv("CORE_BASE_URL", "http://127.0.0.1:9090/api/v1"), os.getenv("CORE_API_KEY", ""), timeout_seconds=30
    )
    v2 = V2Client(
        os.getenv("FASTAPI_BASE_URL", "http://127.0.0.1:8100"), os.getenv("FASTAPI_API_KEY", ""), timeout_seconds=60
    )
    pins = CATALOG_DIR / "pins"
    differences: list[str] = []

    # Core routes and allowed parameters
    routes = core_get_routes(Path(args.routes_file).read_text(encoding="utf-8"))
    core_pin: dict[str, dict[str, Any]] = {}
    for path, permission in routes.items():
        probe = _PATH_PARAM.sub("0", path)
        response = core.get(probe, {"zzprobe": "1"})
        allowed = response.body.get("allowed") if response.status == 400 and isinstance(response.body, dict) else None
        core_pin[path] = {"permission": permission, "allowed": allowed}
    old_core = _load(pins / "core_routes.json")
    differences += _diff("core route", old_core, core_pin)

    # FastAPI /v2 openapi (read with the plain client: /openapi.json is outside /v2/)
    import httpx

    openapi = httpx.get(os.getenv("FASTAPI_BASE_URL", "http://127.0.0.1:8100") + "/openapi.json", timeout=30).json()
    v2_pin = v2_routes(openapi)
    old_v2 = _load(pins / "v2_openapi.json")
    differences += _diff("v2 route", old_v2, v2_pin)

    if args.update:
        _save(pins / "core_routes.json", core_pin)
        _save(pins / "v2_openapi.json", v2_pin)

    # Response shapes of catalogued entries
    try:
        entries, _ = load_catalog()
    except CatalogError as error:
        print(f"catalogue does not load against the pins: {error}")
        return 1
    by_name = {e.name: e for e in entries}
    first_bodies: dict[str, Any] = {}

    def fetch(name: str) -> Any:
        if name in first_bodies:
            return first_bodies[name]
        entry = by_name[name]
        values = dict(entry.sample)
        if entry.sample_from:
            spec = dict(entry.sample_from)
            values[spec["param"]] = _pick(fetch(spec["tool"]), spec["field"])
        path_values = {p.name: values.pop(p.name) for p in entry.params if p.in_path}
        client = core if entry.source == "core" else v2
        response = client.get(fill_path(entry.path, path_values), values)
        if response.status != 200:
            raise RuntimeError(f"{name}: HTTP {response.status} {response.error}")
        first_bodies[name] = response.body
        return response.body

    shape_dir = pins / "shapes"
    for entry in sorted(entries, key=lambda e: e.name):
        try:
            new_shape = flatten_shape(shape_of(fetch(entry.name)))
        except Exception as error:  # report and carry on with the other entries
            differences.append(f"shape {entry.name}: could not fetch ({type(error).__name__}: {error})")
            continue
        old_shape = _load(shape_dir / f"{entry.name}.json")
        if not args.update:
            differences += [f"shape {entry.name}: {line}" for line in _shape_changed(old_shape, new_shape)]
        else:
            merged = dict(old_shape)
            merged.update(new_shape)  # keep paths seen on earlier days (a null today may be a list tomorrow)
            _save(shape_dir / f"{entry.name}.json", dict(sorted(merged.items())))

    for line in differences:
        print(line)
    print(f"{len(differences)} difference(s)" + (" (pins updated)" if args.update else ""))
    return 1 if differences and not args.update else 0


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _save(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
