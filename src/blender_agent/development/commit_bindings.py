"""Resolve commit TaskSpec bindings from verified dependency outputs."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.development.specifications import DevelopmentError
from blender_agent.planning.task_graph import TaskSpec

_IMPLEMENTER_AGENT_ID = "dev-implementer"


@dataclass(frozen=True)
class ResolvedCommitSpecification:
    expected_head: str
    expected_files: list[str]
    commit_message: str
    implementer_task_id: str


def commit_head_binding(implementer_task_id: str) -> str:
    return f"{implementer_task_id}.head"


def commit_files_binding(implementer_task_id: str) -> str:
    return f"{implementer_task_id}.files_touched"


def is_commit_head_binding(value: str, *, implementer_task_id: str) -> bool:
    return value == commit_head_binding(implementer_task_id)


def is_commit_files_binding(files: list[str], *, implementer_task_id: str) -> bool:
    return len(files) == 1 and files[0] == commit_files_binding(implementer_task_id)


def resolve_commit_specification(
    task: TaskSpec,
    context: AgentExecutionContext,
) -> tuple[ResolvedCommitSpecification | None, str | None, dict[str, Any]]:
    spec = task.specification
    implementer_task_id = spec["implementer_task_id"]
    commit_message = spec["commit_message"]
    raw_head = spec["expected_head"]
    raw_files = list(spec["expected_files"])

    dependency, dependency_reason, dependency_outputs = _dependency_result(
        context,
        implementer_task_id=implementer_task_id,
    )
    if dependency_reason is not None:
        return None, dependency_reason, dependency_outputs

    outputs = dependency.outputs or {}
    try:
        expected_head = _resolve_expected_head(
            raw_head,
            implementer_task_id=implementer_task_id,
            outputs=outputs,
        )
        expected_files = _resolve_expected_files(
            raw_files,
            implementer_task_id=implementer_task_id,
            outputs=outputs,
        )
    except DevelopmentError as error:
        return None, str(error), {"binding": raw_head, "files": raw_files}

    return ResolvedCommitSpecification(
        expected_head=expected_head,
        expected_files=expected_files,
        commit_message=commit_message,
        implementer_task_id=implementer_task_id,
    ), None, {}


def _dependency_result(
    context: AgentExecutionContext,
    *,
    implementer_task_id: str,
) -> tuple[AgentExecutionResult | None, str | None, dict[str, Any]]:
    result = context.completed.get(implementer_task_id)
    if result is None:
        return None, "commit_dependency_missing", {"dependency_task_id": implementer_task_id}
    if result.status != "success" or result.agent_id != _IMPLEMENTER_AGENT_ID:
        return None, "commit_dependency_invalid", {
            "dependency_task_id": implementer_task_id,
            "dependency_status": result.status,
            "dependency_agent_id": result.agent_id,
        }
    verification = (result.outputs or {}).get("verification") or {}
    if verification.get("changes_within_scope") is not True:
        return None, "commit_dependency_invalid", {
            "dependency_task_id": implementer_task_id,
            "verification": verification,
        }
    return result, None, {}


def _resolve_expected_head(raw_head: str, *, implementer_task_id: str, outputs: dict[str, Any]) -> str:
    if is_commit_head_binding(raw_head, implementer_task_id=implementer_task_id):
        head = outputs.get("head")
        if not isinstance(head, str) or not head.strip():
            raise DevelopmentError("commit_binding_unresolved:expected_head")
        return head.strip()
    if raw_head.endswith(".head") and "." in raw_head:
        raise DevelopmentError("commit_binding_mismatch:expected_head")
    if not isinstance(raw_head, str) or not raw_head.strip():
        raise DevelopmentError("commit_binding_unresolved:expected_head")
    return raw_head.strip()


def _resolve_expected_files(
    raw_files: list[str],
    *,
    implementer_task_id: str,
    outputs: dict[str, Any],
) -> list[str]:
    if is_commit_files_binding(raw_files, implementer_task_id=implementer_task_id):
        files_touched = outputs.get("files_touched")
        if not isinstance(files_touched, list) or not files_touched:
            raise DevelopmentError("commit_binding_unresolved:expected_files")
        return [_normalize_repo_path(path) for path in files_touched]
    if len(raw_files) == 1 and raw_files[0].endswith(".files_touched"):
        raise DevelopmentError("commit_binding_mismatch:expected_files")
    if not raw_files:
        raise DevelopmentError("commit_binding_unresolved:expected_files")
    return [_normalize_repo_path(path) for path in raw_files]


def _normalize_repo_path(raw: str) -> str:
    if not isinstance(raw, str) or not raw or raw != raw.strip():
        raise DevelopmentError("unsafe_commit_path")
    if raw.startswith("/") or raw.startswith("\\") or "\\" in raw:
        raise DevelopmentError("unsafe_commit_path")
    if any(ord(char) < 32 for char in raw):
        raise DevelopmentError("unsafe_commit_path")
    parts = Path(raw).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise DevelopmentError("unsafe_commit_path")
    if parts[0] == ".git" or raw == ".git":
        raise DevelopmentError("unsafe_commit_path")
    return "/".join(parts)