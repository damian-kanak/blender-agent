"""Orchestrator finish TaskAgent (development.py finish; human merge only)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.development.finish_prerequisites import verify_finish_prerequisites
from blender_agent.development.orchestrator_client import fetch_development_status
from blender_agent.development.specifications import validate_development_task
from blender_agent.planning.task_graph import TaskSpec

StatusProvider = Callable[..., dict[str, Any]]
FinishProvider = Callable[[Path], dict[str, Any]]

_WORKTREE_BLOCKERS = frozenset({
    "dirty_worktree",
    "worktree_status_unknown",
    "worktree_head_mismatch",
    "multiple_worktrees",
})


class OrchestratorFinishAgent:
    agent_id = "dev-orchestrator-finish"

    def __init__(
        self,
        repo_root: Path,
        *,
        status_provider: StatusProvider | None = None,
        finish_provider: FinishProvider | None = None,
    ):
        self._repo_root = repo_root
        self._status_provider = status_provider or (
            lambda **kwargs: fetch_development_status(repo_root, online=False)
        )
        self._finish_provider = finish_provider or _default_finish_provider

    def supports(self, task: TaskSpec) -> bool:
        return task.kind == "orchestrate" and task.component == "finish"

    async def execute(self, task: TaskSpec, context: AgentExecutionContext) -> AgentExecutionResult:
        validate_development_task(task)
        if task.specification["orchestrator_command"] != "finish":
            return _failed(task, "unsupported_orchestrator_command")

        before, worktree_reason = _snapshot_worktree(self._status_provider)
        if worktree_reason is not None:
            return _failed(task, worktree_reason)

        prerequisites = verify_finish_prerequisites(
            self._repo_root,
            context,
            worktree=before,
        )
        if prerequisites is not None:
            reason, outputs = prerequisites
            return _failed(task, reason, outputs=outputs)

        head_before = before["head"]
        branch_before = before["branch"]

        try:
            finish_report = self._finish_provider(self._repo_root)
        except RuntimeError as error:
            return _failed(task, str(error))

        status = finish_report.get("status")
        if status == "blocked":
            return _failed(
                task,
                finish_report.get("reason") or "finish_blocked",
                outputs={"finish_status": status},
            )
        if status != "awaiting_approval":
            return _failed(
                task,
                finish_report.get("reason") or f"finish_{status or 'unexpected'}",
                outputs={"finish_status": status},
            )

        details = finish_report.get("details") or {}
        if details.get("commit") != head_before:
            return _failed(
                task,
                "finish_commit_mismatch",
                outputs={"expected": head_before, "actual": details.get("commit")},
            )
        if details.get("approval_required") != "merge":
            return _failed(task, "finish_approval_invalid", outputs={"details": details})
        if details.get("merge_by") != "human_owner":
            return _failed(task, "finish_merge_by_invalid", outputs={"details": details})

        pr_number = details.get("pr")
        if not isinstance(pr_number, int):
            return _failed(task, "finish_pr_missing", outputs={"details": details})

        after, worktree_reason = _snapshot_worktree(self._status_provider)
        if worktree_reason is not None:
            return _failed(task, worktree_reason)
        if after["head"] != head_before or after["branch"] != branch_before:
            return _failed(task, "checkout_changed", outputs={"before": head_before, "after": after["head"]})

        return AgentExecutionResult(
            task_id=task.task_id,
            status="success",
            agent_id=self.agent_id,
            reason="finish_awaiting_approval",
            outputs={
                "branch": branch_before,
                "head": head_before,
                "tested_sha": head_before,
                "finish_status": status,
                "pr_number": pr_number,
                "approval_required": details.get("approval_required"),
                "merge_by": details.get("merge_by"),
                "blockers": [],
                "run_id": context.run_id,
                "verification": {
                    "finish_ready": True,
                },
            },
        )


def _snapshot_worktree(
    status_provider: StatusProvider,
) -> tuple[dict[str, Any] | None, str | None]:
    try:
        report = status_provider(online=False)
    except RuntimeError:
        return None, "development_status_failed"
    if report.get("status") != "ok":
        return None, report.get("reason") or "development_status_not_ok"
    state = report.get("after") or {}
    dirty = state.get("dirty")
    if dirty is None:
        return None, "worktree_status_unknown"
    if dirty:
        return None, "dirty_worktree"
    for issue in state.get("issues") or []:
        if issue in _WORKTREE_BLOCKERS:
            return None, issue
    branch = state.get("branch")
    head = state.get("commit")
    if not isinstance(branch, str) or not branch:
        return None, "missing_branch"
    if not isinstance(head, str) or not head:
        return None, "missing_head_commit"
    evidence = state.get("evidence") or {}
    return {
        "branch": branch,
        "head": head,
        "tests_evidence": evidence.get("tests") or {},
        "acceptance_evidence": evidence.get("acceptance") or {},
        "pr": state.get("pr") or {},
    }, None


def _default_finish_provider(repo_root: Path) -> dict[str, Any]:
    completed = subprocess.run(
        [sys.executable, "tools/development.py", "finish"],
        cwd=repo_root,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        check=False,
    )
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError(
            f"development_finish_invalid_output:{completed.returncode}:{completed.stdout.strip()[:200]}",
        ) from error


def _failed(
    task: TaskSpec,
    reason: str,
    *,
    outputs: dict[str, Any] | None = None,
) -> AgentExecutionResult:
    return AgentExecutionResult(
        task_id=task.task_id,
        status="failed",
        agent_id=OrchestratorFinishAgent.agent_id,
        reason=reason,
        outputs=outputs or {},
    )