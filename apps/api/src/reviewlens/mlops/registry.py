from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REGISTRY_SCHEMA_VERSION = "mlops-registry-v1"


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def empty_registry() -> dict[str, Any]:
    return {
        "schema_version": REGISTRY_SCHEMA_VERSION,
        "active": None,
        "previous": None,
        "runs": {},
        "history": [],
    }


def load_registry(path: str | Path) -> dict[str, Any]:
    target = Path(path)
    if not target.exists():
        return empty_registry()
    payload = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        return empty_registry()
    base = empty_registry()
    base.update(payload)
    if not isinstance(base.get("runs"), dict):
        base["runs"] = {}
    if not isinstance(base.get("history"), list):
        base["history"] = []
    return base


def save_registry(path: str | Path, registry: dict[str, Any]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(registry, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(target)
    return target


def register_candidate(
    path: str | Path, entry: dict[str, Any], *, history_action: str = "registered"
) -> dict[str, Any]:
    registry = load_registry(path)
    model_version = str(entry["model_version"])
    registry["runs"][model_version] = entry
    registry["history"].append(
        {
            "action": history_action,
            "model_version": model_version,
            "at": utc_now_iso(),
            "status": entry.get("status", "candidate"),
        }
    )
    save_registry(path, registry)
    return registry


def _copy_active(source_path: Path, active_model_path: Path) -> None:
    if not source_path.exists():
        raise FileNotFoundError(f"model artifact missing: {source_path.name}")
    payload = json.loads(source_path.read_text(encoding="utf-8"))
    active_model_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = active_model_path.with_suffix(active_model_path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(active_model_path)


def promote_model(
    registry_path: str | Path,
    active_model_path: str | Path,
    model_version: str,
) -> dict[str, Any]:
    registry = load_registry(registry_path)
    candidate = registry["runs"].get(model_version)
    if not isinstance(candidate, dict):
        raise ValueError("model_not_registered")
    if candidate.get("status") == "rejected":
        raise ValueError("model_rejected")
    if candidate.get("tests_passed") is not True:
        raise ValueError("model_tests_not_passed")
    source = Path(str(candidate["model_path"]))
    _copy_active(source, Path(active_model_path))
    previous = registry.get("active")
    if isinstance(previous, dict):
        registry["previous"] = previous
        old_version = str(previous.get("model_version", ""))
        if old_version in registry["runs"]:
            registry["runs"][old_version]["status"] = "previous"
    active = dict(candidate)
    active["status"] = "promoted"
    active["promoted_at"] = utc_now_iso()
    registry["active"] = active
    registry["runs"][model_version]["status"] = "promoted"
    registry["history"].append(
        {
            "action": "promoted",
            "model_version": model_version,
            "at": active["promoted_at"],
            "status": "promoted",
        }
    )
    save_registry(registry_path, registry)
    return registry


def rollback_model(
    registry_path: str | Path,
    active_model_path: str | Path,
) -> dict[str, Any]:
    registry = load_registry(registry_path)
    previous = registry.get("previous")
    if not isinstance(previous, dict):
        raise ValueError("no_previous_model")
    source = Path(str(previous["model_path"]))
    _copy_active(source, Path(active_model_path))
    current = registry.get("active")
    if isinstance(current, dict):
        current_version = str(current.get("model_version", ""))
        if current_version in registry["runs"]:
            registry["runs"][current_version]["status"] = "rolled_back"
    restored = dict(previous)
    restored["status"] = "promoted"
    restored["promoted_at"] = utc_now_iso()
    registry["active"] = restored
    registry["previous"] = current
    registry["runs"][str(restored["model_version"])]["status"] = "promoted"
    registry["history"].append(
        {
            "action": "rollback",
            "model_version": str(restored["model_version"]),
            "at": restored["promoted_at"],
            "status": "promoted",
        }
    )
    save_registry(registry_path, registry)
    return registry
