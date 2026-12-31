"""Enforce branch and HEAD continuity between coordinated development stages."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult

_DEFAULT_HEAD_KEYS = ("head", "commit")


def branch_head_from_stage(
    result: AgentExecutionResult,
    *,
    head_keys: tuple[str, ...] = _DEFAULT_HEAD_KEYS,
) -> tuple[tuple[str, str] | None, str | None]:
    outputs = result.outputs or {}
    branch = outputs.get("branch")
    if not isinstance(branch, str) or not branch.strip():
        return None, "prior_stage_branch_missing"
    head: str | None = None
    for key in head_keys:
        raw = outputs.get(key)
        if isinstance(raw, str) and raw.strip():
            head = raw.strip()
            break
    if head is None:
        return None, "prior_stage_head_missing"
    return (branch.strip(), head), None


def continuity_drift(
    *,
    expected_branch: str,
    expected_head: str,
    actual_branch: str,
    actual_head: str,
) -> tuple[str, dict[str, Any]] | None:
    if actual_branch == expected_branch and actual_head == expected_head:
        return None
    return "checkout_changed", {
        "expected_branch": expected_branch,
        "expected_head": expected_head,
        "actual_branch": actual_branch,
        "actual_head": actual_head,
    }


def read_git_snapshot(repo_root: Path) -> tuple[str, str]:
    import subprocess

    branch = subprocess.check_output(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=repo_root,
        text=True,
    ).strip()
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo_root, text=True).strip()
    return branch, head


def verify_prior_stage_continuity(
    repo_root: Path,
    context: AgentExecutionContext,
    prior_task_id: str,
    *,
    prior_agent_id: str | None = None,
    head_keys: tuple[str, ...] = _DEFAULT_HEAD_KEYS,
    worktree: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]] | None:
    """Return failure reason and outputs when the live worktree drifted from a prior stage."""
    prior = context.completed.get(prior_task_id)
    if prior is None:
        return "prior_stage_missing", {"prior_task_id": prior_task_id}
    if prior.status != "success":
        return "prior_stage_not_verified", {
            "prior_task_id": prior_task_id,
            "status": prior.status,
        }
    if prior_agent_id is not None and prior.agent_id != prior_agent_id:
        return "prior_stage_not_verified", {
            "prior_task_id": prior_task_id,
            "agent_id": prior.agent_id,
        }

    branch_head, missing_reason = branch_head_from_stage(prior, head_keys=head_keys)
    if branch_head is None:
        return missing_reason, {"prior_task_id": prior_task_id}

    expected_branch, expected_head = branch_head
    if worktree is not None:
        actual_branch = worktree.get("branch")
        actual_head = worktree.get("head")
        if not isinstance(actual_branch, str) or not isinstance(actual_head, str):
            return "worktree_snapshot_invalid", {"prior_task_id": prior_task_id}
    else:
        actual_branch, actual_head = read_git_snapshot(repo_root)

    return continuity_drift(
        expected_branch=expected_branch,
        expected_head=expected_head,
        actual_branch=actual_branch,
        actual_head=actual_head,
    )