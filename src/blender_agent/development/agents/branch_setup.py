"""Branch setup TaskAgent using Development Orchestrator status (read-only)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.development.checklist import verify_checklist_ancestry
from blender_agent.development.orchestrator_client import fetch_development_status
from blender_agent.development.specifications import DevelopmentError, validate_development_task
from blender_agent.planning.task_graph import TaskSpec

StatusProvider = Callable[..., dict[str, Any]]
ChecklistVerifier = Callable[..., dict[str, Any]]
MainResolver = Callable[[Path], str]

_WORKTREE_BLOCKERS = frozenset({
    "dirty_worktree",
    "worktree_status_unknown",
    "worktree_head_mismatch",
    "multiple_worktrees",
})


class BranchSetupAgent:
    agent_id = "dev-branch-setup"

    def __init__(
        self,
        repo_root: Path,
        *,
        status_provider: StatusProvider | None = None,
        checklist_verifier: ChecklistVerifier | None = None,
        main_resolver: MainResolver | None = None,
    ):
        self._repo_root = repo_root
        self._status_provider = status_provider or (
            lambda *, online=False: fetch_development_status(repo_root, online=online)
        )
        self._checklist_verifier = checklist_verifier or verify_checklist_ancestry
        self._main_resolver = main_resolver or self._default_main_ref

    def supports(self, task: TaskSpec) -> bool:
        return task.kind == "setup" and task.component == "branch"

    async def execute(self, task: TaskSpec, context: AgentExecutionContext) -> AgentExecutionResult:
        validate_development_task(task)
        expected_branch = task.specification["branch_name"]
        expected_checklist = task.specification["checklist_path"]

        try:
            report = self._status_provider(online=False)
        except RuntimeError as error:
            return _failed(task, str(error))

        if report.get("status") != "ok":
            return _failed(task, report.get("reason") or "development_status_not_ok")

        state = report.get("after") or {}
        branch = state.get("branch")
        if branch != expected_branch:
            return _failed(task, "branch_mismatch", outputs={"expected": expected_branch, "actual": branch})

        dirty = state.get("dirty")
        issues = list(state.get("issues") or [])
        if dirty is None:
            return _failed(task, "worktree_status_unknown")
        if dirty:
            return _failed(task, "dirty_worktree", outputs={"dirty": True})
        for issue in issues:
            if issue in _WORKTREE_BLOCKERS:
                return _failed(task, issue)

        head = state.get("commit")
        if not isinstance(head, str) or not head:
            return _failed(task, "missing_head_commit")

        try:
            main = self._main_resolver(self._repo_root)
            checklist = self._checklist_verifier(
                self._repo_root,
                branch=expected_branch,
                head=head,
                main=main,
                expected_path=expected_checklist,
            )
        except DevelopmentError as error:
            return _failed(task, str(error))

        return AgentExecutionResult(
            task_id=task.task_id,
            status="success",
            agent_id=self.agent_id,
            reason="branch_ready",
            outputs={
                "branch": branch,
                "head": head,
                "checklist_path": checklist["checklist_path"],
                "checklist_commit": checklist["checklist_commit"],
                "dirty": False,
                "run_id": context.run_id,
                "verification": {
                    "branch_matches": True,
                    "checklist_present": True,
                    "worktree_snapshot": True,
                },
            },
        )

    @staticmethod
    def _default_main_ref(repo_root: Path) -> str:
        import subprocess

        return subprocess.check_output(
            ["git", "rev-parse", "origin/main"],
            cwd=repo_root,
            text=True,
        ).strip()


def _failed(
    task: TaskSpec,
    reason: str,
    *,
    outputs: dict[str, Any] | None = None,
) -> AgentExecutionResult:
    return AgentExecutionResult(
        task_id=task.task_id,
        status="failed",
        agent_id=BranchSetupAgent.agent_id,
        reason=reason,
        outputs=outputs or {},
    )