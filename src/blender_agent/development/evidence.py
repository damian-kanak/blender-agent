"""Acceptance evidence helpers delegating to Development Orchestrator rules."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from blender_agent.development.checklist import _development_module
from blender_agent.development.specifications import DevelopmentError


def write_acceptance_evidence(
    repo_root: Path,
    *,
    head: str,
    criteria: dict[str, bool],
    evidence_path: str = "output/evidence/acceptance.json",
) -> None:
    if evidence_path != "output/evidence/acceptance.json":
        raise DevelopmentError("unsupported_evidence_path")
    orchestrator = _development_module(repo_root)
    try:
        orchestrator.save_acceptance(repo_root, head, criteria, "passed")
    except orchestrator.Blocked as error:
        raise DevelopmentError(str(error)) from error


def verify_recorded_acceptance(
    repo_root: Path,
    *,
    head: str,
    criteria: list[str],
) -> dict[str, Any]:
    orchestrator = _development_module(repo_root)
    try:
        orchestrator.verify_acceptance(repo_root, head, criteria)
    except orchestrator.Blocked as error:
        raise DevelopmentError(str(error)) from error
    path = repo_root / "output" / "evidence" / "acceptance.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        "acceptance_commit": data.get("commit"),
        "criteria": data.get("criteria"),
    }