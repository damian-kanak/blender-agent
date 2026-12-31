"""Coordinated-stage prerequisites before recording acceptance evidence."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.development.worktree_continuity import verify_prior_stage_continuity

_RUN_TESTS_TASK_ID = "run_tests"
_TEST_RUNNER_AGENT_ID = "dev-test-runner"


def verify_acceptance_prerequisites(
    repo_root: Path,
    context: AgentExecutionContext,
    *,
    worktree: dict[str, Any],
) -> tuple[str, dict[str, Any]] | None:
    """Require run_tests continuity, verified test evidence, and matching commit SHA."""
    continuity = verify_prior_stage_continuity(
        repo_root,
        context,
        _RUN_TESTS_TASK_ID,
        prior_agent_id=_TEST_RUNNER_AGENT_ID,
        head_keys=("head",),
        worktree=worktree,
    )
    if continuity is not None:
        return continuity

    tests = context.completed.get(_RUN_TESTS_TASK_ID)
    if tests is None:
        return "run_tests_not_verified", {"prior_task_id": _RUN_TESTS_TASK_ID}
    if tests.status != "success" or tests.agent_id != _TEST_RUNNER_AGENT_ID:
        return "run_tests_not_verified", {
            "status": tests.status,
            "agent_id": tests.agent_id,
        }

    outputs = tests.outputs or {}
    verification = outputs.get("verification") or {}
    if verification.get("tests_passed") is not True:
        return "run_tests_not_verified", {"verification": verification}
    if verification.get("tests_evidence_current") is not True:
        return "run_tests_not_verified", {"verification": verification}

    head = worktree.get("head")
    branch = worktree.get("branch")
    if not isinstance(head, str) or not isinstance(branch, str):
        return "worktree_snapshot_invalid", {}

    tests_head = outputs.get("head")
    tests_branch = outputs.get("branch")
    evidence_commit = outputs.get("tests_evidence_commit")
    if tests_head != head or tests_branch != branch:
        return "commit_continuity_broken", {
            "worktree_head": head,
            "run_tests_head": tests_head,
            "worktree_branch": branch,
            "run_tests_branch": tests_branch,
        }
    if evidence_commit != head:
        return "tests_evidence_mismatch", {
            "expected": head,
            "tests_evidence_commit": evidence_commit,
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


def run_tests_execution_result(
    *,
    branch: str,
    head: str,
    status: str = "success",
    agent_id: str = _TEST_RUNNER_AGENT_ID,
    verification: dict[str, Any] | None = None,
) -> AgentExecutionResult:
    verification = verification or {
        "tests_passed": True,
        "tests_evidence_current": True,
    }
    return AgentExecutionResult(
        task_id=_RUN_TESTS_TASK_ID,
        status=status,
        agent_id=agent_id,
        reason="tests_passed" if status == "success" else "tests_failed",
        outputs={
            "branch": branch,
            "head": head,
            "tests_evidence_commit": head,
            "verification": verification,
        },
    )