"""Atomic JSON checkpoints for coordinated task execution."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def normalize_json_compatible(value: Any) -> Any:
    """Recursively coerce values to forms that match JSON load (tuples become lists)."""
    if isinstance(value, dict):
        return {str(key): normalize_json_compatible(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [normalize_json_compatible(item) for item in value]
    if isinstance(value, list):
        return [normalize_json_compatible(item) for item in value]
    return value


def atomic_write_json(path: Path, payload: dict[str, Any]):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, allow_nan=False, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(path)


def load_checkpoint(path: Path) -> dict[str, Any]:
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(loaded.get("plan"), list):
        loaded["plan"] = normalize_json_compatible(loaded["plan"])
    return loaded