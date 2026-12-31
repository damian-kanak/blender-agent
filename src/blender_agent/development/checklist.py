"""Read-only acceptance checklist ancestry checks (orchestrator rules)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from blender_agent.development.specifications import DevelopmentError


def _git(repo_root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=repo_root, text=True).strip()


def _unique_fields(pairs: list[tuple[str, Any]]):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise DevelopmentError("invalid_checklist")
    return fields


def _checklist_path(branch: str) -> str:
    return f"docs/acceptance/{branch}.json"


def verify_checklist_ancestry(
    repo_root: Path,
    *,
    branch: str,
    head: str,
    main: str,
    expected_path: str | None = None,
) -> dict[str, Any]:
    """Mirror tools/development.py committed_checklist without mutating the repo."""
    path = expected_path or _checklist_path(branch)
    literal = path
    if not (repo_root / path).is_file():
        raise DevelopmentError("checklist_missing")
    history = _git(repo_root, "rev-list", "--parents", f"{main}..{head}").splitlines()
    if not history:
        raise DevelopmentError("implementation_missing")
    parents = {row.split()[0]: row.split()[1:] for row in history}
    roots = [sha for sha, refs in parents.items() if parents.keys().isdisjoint(refs)]
    if len(roots) != 1 or len(parents[roots[0]]) != 1:
        raise DevelopmentError("ambiguous_checklist_history")
    first = roots[0]
    files = _git(
        repo_root,
        "diff-tree",
        "--no-commit-id",
        "--no-renames",
        "--name-only",
        "-r",
        "-z",
        first,
    )
    if files != literal + "\0":
        raise DevelopmentError("checklist_must_be_first_commit")
    if first == head:
        raise DevelopmentError("implementation_missing")
    edits = _git(
        repo_root,
        "rev-list",
        "--full-history",
        "--simplify-merges",
        f"{first}..{head}",
        "--",
        f":(literal){literal}",
    )
    if edits:
        raise DevelopmentError("checklist_modified")
    try:
        spec = json.loads(
            _git(repo_root, "show", f"{first}:{path}"),
            object_pairs_hook=_unique_fields,
        )
    except (ValueError, subprocess.CalledProcessError, json.JSONDecodeError):
        raise DevelopmentError("invalid_checklist") from None
    items = spec.get("criteria") if isinstance(spec, dict) else None
    if not (
        isinstance(items, list)
        and items
        and all(isinstance(item, str) and item.strip() and item == item.strip() for item in items)
        and len(set(items)) == len(items)
    ):
        raise DevelopmentError("invalid_checklist")
    return {"checklist_commit": first, "criteria": items, "checklist_path": path}