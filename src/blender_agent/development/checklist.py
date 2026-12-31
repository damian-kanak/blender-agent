"""Read-only acceptance checklist checks via Development Orchestrator rules."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from blender_agent.development.specifications import DevelopmentError


def _development_module(repo_root: Path):
    tools = repo_root / "tools"
    if not (tools / "development.py").is_file():
        checkout_root = Path(__file__).resolve().parents[3]
        tools = checkout_root / "tools"
    if not (tools / "development.py").is_file():
        raise DevelopmentError("development_orchestrator_unavailable")
    path = str(tools)
    if path not in sys.path:
        sys.path.insert(0, path)
    import development

    return development


def verify_checklist_ancestry(
    repo_root: Path,
    *,
    branch: str,
    head: str,
    main: str,
    expected_path: str | None = None,
    require_implementation: bool = False,
) -> dict[str, Any]:
    """Delegate to tools.development.committed_checklist (branch setup allows checklist-only HEAD)."""
    orchestrator = _development_module(repo_root)
    path = expected_path or orchestrator.checklist_path(branch)
    if not (repo_root / path).is_file():
        raise DevelopmentError("checklist_missing")
    try:
        first, items, spec = orchestrator.committed_checklist(
            repo_root,
            branch,
            main,
            head,
            require_implementation=require_implementation,
        )
    except orchestrator.Blocked as error:
        raise DevelopmentError(str(error)) from error
    return {
        "checklist_commit": first,
        "criteria": items,
        "checklist_path": path,
        "spec": spec,
    }