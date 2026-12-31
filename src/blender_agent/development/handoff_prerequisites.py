"""Coordinated-stage prerequisites before PR handoff (C5.6)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.development.worktree_continuity import verify_prior_stage_continuity

_ORCHESTRATOR_FINISH_TASK_ID = "orchestrator_finish"
_ORCHESTRATOR_FINISH_AGENT_ID = "dev-orchestrator-finish"


def verify_handoff_prerequisites(
    repo_root: Path,
    context: AgentExecutionContext,
    *,
    worktree: dict[str, Any],
) -> tuple[str, dict[str, Any]] | None:
    """Require a verified finish stage aligned with the inspector worktree snapshot."""
    continuity = verify_prior_stage_continuity(
        repo_root,
        context,
        _ORCHESTRATOR_FINISH_TASK_ID,
        prior_agent_id=_ORCHESTRATOR_FINISH_AGENT_ID,
        head_keys=("head", "tested_sha"),
        worktree=worktree,
    )
    if continuity is not None:
        return continuity

    finish = context.completed.get(_ORCHESTRATOR_FINISH_TASK_ID)
    if finish is None:
        return "orchestrator_finish_not_verified", {"prior_task_id": _ORCHESTRATOR_FINISH_TASK_ID}
    if finish.status != "success" or finish.agent_id != _ORCHESTRATOR_FINISH_AGENT_ID:
        return "orchestrator_finish_not_verified", {
            "status": finish.status,
            "agent_id": finish.agent_id,
        }

    outputs = finish.outputs or {}
    verification = outputs.get("verification") or {}
    if verification.get("finish_ready") is not True:
        return "orchestrator_finish_not_verified", {"verification": verification}
    if outputs.get("finish_status") != "awaiting_approval":
        return "orchestrator_finish_not_verified", {"finish_status": outputs.get("finish_status")}

    head = worktree.get("head")
    branch = worktree.get("branch")
    if not isinstance(head, str) or not isinstance(branch, str):
        return "worktree_snapshot_invalid", {}

    tested_sha = outputs.get("tested_sha") or outputs.get("head")
    if tested_sha != head or outputs.get("branch") != branch:
        return "commit_continuity_broken", {
            "worktree_head": head,
            "tested_sha": tested_sha,
            "worktree_branch": branch,
            "finish_branch": outputs.get("branch"),
        }

    pr_number = outputs.get("pr_number")
    if not isinstance(pr_number, int):
        return "orchestrator_finish_not_verified", {"pr_number": pr_number}

    return None


def orchestrator_finish_execution_result(
    *,
    branch: str,
    head: str,
    pr_number: int,
    status: str = "success",
    agent_id: str = _ORCHESTRATOR_FINISH_AGENT_ID,
) -> AgentExecutionResult:
    return AgentExecutionResult(
        task_id=_ORCHESTRATOR_FINISH_TASK_ID,
        status=status,
        agent_id=agent_id,
        reason="finish_awaiting_approval" if status == "success" else "finish_failed",
        outputs={
            "branch": branch,
            "head": head,
            "tested_sha": head,
            "finish_status": "awaiting_approval",
            "pr_number": pr_number,
            "approval_required": "merge",
            "merge_by": "human_owner",
            "blockers": [],
            "verification": {"finish_ready": status == "success"},
        },
    )