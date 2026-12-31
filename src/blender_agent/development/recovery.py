"""Safe development resume gates on top of 19B coordinator recovery (Experiment 19C C6.2)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from blender_agent.coordination.checkpoints import load_checkpoint
from blender_agent.coordination.recovery import (
    CheckpointRecoveryError,
    validate_checkpoint_for_resume,
)
from blender_agent.development.checkpoints import capture_worktree_snapshot
from blender_agent.planning.task_graph import TaskSpec

SAFE_RESUME_TASK_IDS = frozenset({"scope_plan", "commit_change"})
_REQUIRED_SNAPSHOT_KEYS = ("repository", "branch", "head", "dirty")


def validate_development_resume(
    checkpoint_path: Path,
    *,
    repo_root: Path,
    tasks: list[TaskSpec],
    run_id: str,
) -> dict[str, Any]:
    """Fail closed unless a development checkpoint is safe to resume.

    Reuses 19B `validate_checkpoint_for_resume` for run, plan and interruption
    checks, then applies development-specific worktree and stage gates.
    """
    if not checkpoint_path.is_file():
        raise CheckpointRecoveryError("checkpoint_missing")
    saved = load_checkpoint(checkpoint_path)
    validate_checkpoint_for_resume(saved, tasks=tasks, run_id=run_id)
    _validate_worktree_gates(saved, repo_root=repo_root)
    _validate_safe_resume_stage(saved)
    return saved


def _validate_worktree_gates(saved: dict[str, Any], *, repo_root: Path) -> None:
    snapshot = saved.get("worktree")
    if not isinstance(snapshot, dict):
        raise CheckpointRecoveryError("worktree_snapshot_missing")
    if any(key not in snapshot for key in _REQUIRED_SNAPSHOT_KEYS):
        raise CheckpointRecoveryError("worktree_snapshot_invalid")
    saved_repository = snapshot.get("repository")
    saved_branch = snapshot.get("branch")
    saved_head = snapshot.get("head")
    saved_dirty = snapshot.get("dirty")
    if (
        not isinstance(saved_repository, str)
        or not saved_repository.strip()
        or not isinstance(saved_branch, str)
        or not saved_branch.strip()
        or not isinstance(saved_head, str)
        or not saved_head.strip()
        or not isinstance(saved_dirty, bool)
    ):
        raise CheckpointRecoveryError("worktree_snapshot_invalid")

    live = capture_worktree_snapshot(repo_root)
    if _normalized_repository(saved_repository) != live["repository"]:
        raise CheckpointRecoveryError("repository_mismatch")
    if saved_branch != live["branch"]:
        raise CheckpointRecoveryError("branch_mismatch")
    if saved_head != live["head"]:
        raise CheckpointRecoveryError("head_mismatch")
    if saved_dirty is not False:
        raise CheckpointRecoveryError("saved_worktree_dirty")
    if live["dirty"] is not False:
        raise CheckpointRecoveryError("current_worktree_dirty")


def _validate_safe_resume_stage(saved: dict[str, Any]) -> None:
    event = saved.get("event") or {}
    task_id = event.get("task_id")
    if event.get("kind") != "task_complete" or task_id not in SAFE_RESUME_TASK_IDS:
        raise CheckpointRecoveryError("unsafe_resume_stage")
    completed = (saved.get("completed") or {}).get(task_id) or {}
    outcome = (saved.get("outcomes") or {}).get(task_id) or {}
    if completed.get("status") != "success" or outcome.get("status") != "success":
        raise CheckpointRecoveryError("unsafe_resume_stage")


def _normalized_repository(value: str) -> str:
    return str(Path(value).resolve())

