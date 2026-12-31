"""Implementer TaskAgent applying a predefined patch after safety checks."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.development.fingerprints import fingerprint_worktree_files
from blender_agent.development.orchestrator_client import fetch_development_status
from blender_agent.development.patch import apply_predefined_patch, checklist_path_for_branch
from blender_agent.development.specifications import DevelopmentError, validate_development_task
from blender_agent.development.worktree_continuity import verify_prior_stage_continuity
from blender_agent.planning.task_graph import TaskSpec

StatusProvider = Callable[..., dict[str, Any]]
PatchProvider = Callable[[TaskSpec, AgentExecutionContext], str]

_WORKTREE_BLOCKERS = frozenset({
    "dirty_worktree",
    "worktree_status_unknown",
    "worktree_head_mismatch",
    "multiple_worktrees",
})


class ImplementerAgent:
    agent_id = "dev-implementer"

    def __init__(
        self,
        repo_root: Path,
        *,
        status_provider: StatusProvider | None = None,
        patch_provider: PatchProvider | None = None,
    ):
        self._repo_root = repo_root
        self._status_provider = status_provider or (
            lambda **kwargs: fetch_development_status(repo_root, online=False)
        )
        self._patch_provider = patch_provider or _missing_patch_provider

    def supports(self, task: TaskSpec) -> bool:
        return task.kind == "implement" and task.component == "code"

    async def execute(self, task: TaskSpec, context: AgentExecutionContext) -> AgentExecutionResult:
        validate_development_task(task)
        allowed_paths = list(task.specification["allowed_paths"])
        max_loc_delta = task.specification["max_loc_delta"]

        before, worktree_reason = _snapshot_worktree(self._status_provider)
        if worktree_reason is not None:
            return _failed(task, worktree_reason)

        continuity = verify_prior_stage_continuity(
            self._repo_root,
            context,
            "scope_plan",
            prior_agent_id="dev-scope-planner",
            head_keys=("head",),
            worktree=before,
        )
        if continuity is not None:
            reason, outputs = continuity
            return _failed(task, reason, outputs=outputs)

        try:
            patch_text = self._patch_provider(task, context)
        except DevelopmentError as error:
            return _failed(task, str(error))

        try:
            inspection = apply_predefined_patch(
                self._repo_root,
                patch_text,
                allowed_paths=allowed_paths,
                max_loc_delta=max_loc_delta,
                protected_paths=[checklist_path_for_branch(before["branch"])],
            )
        except DevelopmentError as error:
            return _failed(task, str(error))

        after_head = _git_head(self._repo_root)
        after_branch = _git_branch(self._repo_root)
        if after_branch != before["branch"]:
            return _failed(task, "branch_changed", outputs={"before": before["branch"], "after": after_branch})
        if after_head != before["head"]:
            return _failed(task, "head_changed", outputs={"before": before["head"], "after": after_head})

        files_touched = list(inspection.files)
        try:
            file_fingerprints = fingerprint_worktree_files(self._repo_root, files_touched)
        except DevelopmentError as error:
            return _failed(task, str(error))

        return AgentExecutionResult(
            task_id=task.task_id,
            status="success",
            agent_id=self.agent_id,
            reason="patch_applied",
            outputs={
                "branch": after_branch,
                "head": after_head,
                "files_touched": files_touched,
                "file_fingerprints": file_fingerprints,
                "diff_stat": {
                    "files": len(inspection.files),
                    "insertions": inspection.insertions,
                    "deletions": inspection.deletions,
                    "loc_delta": inspection.loc_delta,
                },
                "run_id": context.run_id,
                "verification": {
                    "changes_within_scope": True,
                },
            },
        )


def _missing_patch_provider(task: TaskSpec, context: AgentExecutionContext) -> str:
    raise DevelopmentError("patch_required")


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
    return {"branch": branch, "head": head}, None


def _git_head(repo_root: Path) -> str:
    import subprocess

    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo_root, text=True).strip()


def _git_branch(repo_root: Path) -> str:
    import subprocess

    return subprocess.check_output(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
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
        agent_id=ImplementerAgent.agent_id,
        reason=reason,
        outputs=outputs or {},
    )
