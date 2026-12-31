"""Coordinated-stage prerequisites before orchestrator finish (C5.5)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.development.worktree_continuity import verify_prior_stage_continuity

_RECORD_ACCEPTANCE_TASK_ID = "record_acceptance"
_ACCEPTANCE_WRITER_AGENT_ID = "dev-acceptance-writer"


def verify_finish_prerequisites(
    repo_root: Path,
    context: AgentExecutionContext,
    *,
    worktree: dict[str, Any],
) -> tuple[str, dict[str, Any]] | None:
    """Require record_acceptance continuity and current passing acceptance at HEAD."""
    continuity = verify_prior_stage_continuity(
        repo_root,
        context,
        _RECORD_ACCEPTANCE_TASK_ID,
        prior_agent_id=_ACCEPTANCE_WRITER_AGENT_ID,
        head_keys=("head",),
        worktree=worktree,
    )
    if continuity is not None:
        return continuity

    acceptance = context.completed.get(_RECORD_ACCEPTANCE_TASK_ID)
    if acceptance is None:
        return "record_acceptance_not_verified", {"prior_task_id": _RECORD_ACCEPTANCE_TASK_ID}
    if acceptance.status != "success" or acceptance.agent_id != _ACCEPTANCE_WRITER_AGENT_ID:
        return "record_acceptance_not_verified", {
            "status": acceptance.status,
            "agent_id": acceptance.agent_id,
        }

    outputs = acceptance.outputs or {}
    verification = outputs.get("verification") or {}
    if verification.get("acceptance_recorded") is not True:
        return "record_acceptance_not_verified", {"verification": verification}

    head = worktree.get("head")
    branch = worktree.get("branch")
    if not isinstance(head, str) or not isinstance(branch, str):
        return "worktree_snapshot_invalid", {}

    acceptance_head = outputs.get("head")
    acceptance_commit = outputs.get("acceptance_commit")
    if acceptance_head != head or outputs.get("branch") != branch:
        return "commit_continuity_broken", {
            "worktree_head": head,
            "acceptance_head": acceptance_head,
            "worktree_branch": branch,
            "acceptance_branch": outputs.get("branch"),
        }
    if acceptance_commit != head:
        return "acceptance_evidence_mismatch", {
            "worktree_head": head,
            "acceptance_commit": acceptance_commit,
        }

    acceptance_evidence = worktree.get("acceptance_evidence") or {}
    if acceptance_evidence.get("status") != "current":
        return f"acceptance_{acceptance_evidence.get('status', 'missing')}", {
            "acceptance_evidence": acceptance_evidence,
        }
    if acceptance_evidence.get("result") != "passed":
        return f"acceptance_{acceptance_evidence.get('result', 'not_passed')}", {
            "acceptance_evidence": acceptance_evidence,
        }
    if acceptance_evidence.get("commit") != head:
        return "acceptance_evidence_mismatch", {
            "worktree_head": head,
            "acceptance_evidence_commit": acceptance_evidence.get("commit"),
        }

    tests_evidence = worktree.get("tests_evidence") or {}
    if tests_evidence.get("status") != "current":
        return f"tests_{tests_evidence.get('status', 'missing')}", {"tests_evidence": tests_evidence}
    if tests_evidence.get("result") != "passed":
        return f"tests_{tests_evidence.get('result', 'not_passed')}", {"tests_evidence": tests_evidence}
    if tests_evidence.get("commit") != head:
        return "tests_evidence_mismatch", {
            "worktree_head": head,
            "tests_evidence_commit": tests_evidence.get("commit"),
        }

    return None


def record_acceptance_execution_result(
    *,
    branch: str,
    head: str,
    status: str = "success",
    agent_id: str = _ACCEPTANCE_WRITER_AGENT_ID,
) -> AgentExecutionResult:
    return AgentExecutionResult(
        task_id=_RECORD_ACCEPTANCE_TASK_ID,
        status=status,
        agent_id=agent_id,
        reason="acceptance_recorded" if status == "success" else "acceptance_failed",
        outputs={
            "branch": branch,
            "head": head,
            "acceptance_commit": head,
            "verification": {"acceptance_recorded": status == "success"},
        },
    )