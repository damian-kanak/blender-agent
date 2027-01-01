"""Implementer TaskAgent applying predefined or model-generated patches after safety checks."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from blender_agent.budget.pricing import BudgetExceeded
from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.development.fingerprints import fingerprint_worktree_file, fingerprint_worktree_files
from blender_agent.development.implementation_context import build_bounded_implementation_context
from blender_agent.development.orchestrator_client import fetch_development_status
from blender_agent.development.patch import apply_predefined_patch, checklist_path_for_branch
from blender_agent.development.patch_provider import ModelPatchProvider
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
_DEFAULT_MAX_CONTEXT_BYTES = 100_000


class ImplementerAgent:
    agent_id = "dev-implementer"

    def __init__(
        self,
        repo_root: Path,
        *,
        status_provider: StatusProvider | None = None,
        patch_provider: PatchProvider | None = None,
        model_patch_provider: ModelPatchProvider | None = None,
    ):
        self._repo_root = repo_root
        self._status_provider = status_provider or (
            lambda **kwargs: fetch_development_status(repo_root, online=False)
        )
        self._patch_provider = patch_provider or _missing_patch_provider
        self._model_patch_provider = model_patch_provider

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

        model_provider = self._model_provider_for_task(task)
        try:
            patch_text, patch_usage = await self._resolve_patch_text(
                task,
                context,
                before=before,
                allowed_paths=allowed_paths,
                max_loc_delta=max_loc_delta,
            )
        except DevelopmentError as error:
            return _failed(
                task,
                str(error),
                outputs=_patch_generation_outputs(model_provider),
            )
        except PermissionError:
            return _failed(
                task,
                "patch_approval_declined",
                outputs=_patch_generation_outputs(model_provider),
            )
        except BudgetExceeded:
            return _failed(
                task,
                "budget_exceeded",
                outputs=_patch_generation_outputs(model_provider),
            )

        try:
            inspection = apply_predefined_patch(
                self._repo_root,
                patch_text,
                allowed_paths=allowed_paths,
                max_loc_delta=max_loc_delta,
                protected_paths=[checklist_path_for_branch(before["branch"])],
            )
        except DevelopmentError as error:
            return _failed(
                task,
                str(error),
                outputs=_merge_patch_usage(_patch_generation_outputs(model_provider), patch_usage),
            )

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

        print_literal = task.specification.get("validate_print_literal")
        if print_literal is not None:
            if not isinstance(print_literal, str) or not print_literal:
                return _failed(task, "invalid_print_literal")
            try:
                from blender_agent.development.live_demo_validation import validate_app_py_prints_literal

                validate_app_py_prints_literal(
                    self._repo_root / "src" / "app.py",
                    literal=print_literal,
                )
            except DevelopmentError as error:
                return _failed(
                    task,
                    str(error),
                    outputs=_merge_patch_usage(_patch_generation_outputs(model_provider), patch_usage),
                )

        outputs: dict[str, Any] = {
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
        }
        if patch_usage is not None:
            outputs["patch_generation"] = patch_usage

        return AgentExecutionResult(
            task_id=task.task_id,
            status="success",
            agent_id=self.agent_id,
            reason="patch_applied",
            outputs=outputs,
        )

    async def _resolve_patch_text(
        self,
        task: TaskSpec,
        context: AgentExecutionContext,
        *,
        before: dict[str, str],
        allowed_paths: list[str],
        max_loc_delta: int,
    ) -> tuple[str, dict[str, Any] | None]:
        if _requests_model_generation(task):
            return await self._model_generated_patch_text(
                task,
                before=before,
                allowed_paths=allowed_paths,
                max_loc_delta=max_loc_delta,
            )
        patch_text = self._patch_provider(task, context)
        return patch_text, None

    async def _model_generated_patch_text(
        self,
        task: TaskSpec,
        *,
        before: dict[str, str],
        allowed_paths: list[str],
        max_loc_delta: int,
    ) -> tuple[str, dict[str, Any]]:
        provider = self._model_patch_provider
        if provider is None:
            raise DevelopmentError("model_patch_provider_required")

        source_files = list(task.specification["source_files"])
        max_context_bytes = task.specification.get("max_context_bytes", _DEFAULT_MAX_CONTEXT_BYTES)
        if type(max_context_bytes) is not int:
            raise DevelopmentError("unsupported_specification")

        bounded = build_bounded_implementation_context(
            self._repo_root,
            instruction=task.instruction,
            source_files=source_files,
            max_total_bytes=max_context_bytes,
        )
        source_fingerprints = {
            entry.path: entry.fingerprint for entry in bounded.source_files
        }

        patch_text, _inspection = await provider.generate_patch(
            bounded,
            repo_root=self._repo_root,
            allowed_paths=allowed_paths,
            max_loc_delta=max_loc_delta,
        )

        after, worktree_reason = _snapshot_worktree(self._status_provider)
        if worktree_reason is not None:
            raise DevelopmentError(worktree_reason)
        if after["branch"] != before["branch"]:
            raise DevelopmentError("branch_changed_during_patch_generation")
        if after["head"] != before["head"]:
            raise DevelopmentError("head_changed_during_patch_generation")

        for path, expected in source_fingerprints.items():
            actual = fingerprint_worktree_file(self._repo_root, path)
            if actual != expected:
                raise DevelopmentError("source_fingerprint_changed")

        return patch_text, provider.patch_usage()

    def _model_provider_for_task(self, task: TaskSpec) -> ModelPatchProvider | None:
        if not _requests_model_generation(task):
            return None
        return self._model_patch_provider


def _requests_model_generation(task: TaskSpec) -> bool:
    return "source_files" in task.specification


def _missing_patch_provider(task: TaskSpec, context: AgentExecutionContext) -> str:
    raise DevelopmentError("patch_required")


def _patch_generation_outputs(provider: ModelPatchProvider | None) -> dict[str, Any]:
    if provider is None:
        return {}
    usage = provider.patch_usage()
    if not usage.get("gateway_called"):
        return {}
    return {"patch_generation": dict(usage)}


def _merge_patch_usage(primary: dict[str, Any], patch_usage: dict[str, Any] | None) -> dict[str, Any]:
    outputs = dict(primary)
    if patch_usage is not None:
        outputs["patch_generation"] = patch_usage
    return outputs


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