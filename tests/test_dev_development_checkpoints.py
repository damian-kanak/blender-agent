"""Development workflow execution checkpoints (Experiment 19C C6.1)."""
from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path

import pytest

from blender_agent.coordination import coordinator as coordination_coordinator
from blender_agent.coordination.checkpoints import load_checkpoint
from blender_agent.development.checkpoints import capture_worktree_snapshot, repository_identity
from blender_agent.development.coordination import run_full_development_coordination
from tests.test_dev_full_coordination import (
    BRANCH,
    app_patch,
    coordination_repo,
    finish_with_synced_remote,
)

class RunInterrupted(Exception):
    pass


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def assert_worktree_checkpoint(worktree: dict, *, repo: Path, expected_branch: str) -> None:
    assert worktree["repository"] == repository_identity(repo)
    assert worktree["branch"] == expected_branch
    assert worktree["head"] == git(repo, "rev-parse", "HEAD")
    assert worktree["dirty"] is False
    assert isinstance(worktree["head"], str) and len(worktree["head"]) == 40


def test_capture_worktree_snapshot_records_branch_head_and_cleanliness(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    for field in ("AUTHOR", "COMMITTER"):
        os.environ[f"GIT_{field}_NAME"] = "Fixture"
        os.environ[f"GIT_{field}_EMAIL"] = "fixture@example.org"
    os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
    git(root, "init", "-b", "experiment-19c-checkpoint")
    (root / "tracked.txt").write_text("ok\n", encoding="utf-8")
    git(root, "add", "tracked.txt")
    git(root, "commit", "-m", "init")
    snapshot = capture_worktree_snapshot(root)
    assert snapshot == {
        "repository": repository_identity(root),
        "branch": "experiment-19c-checkpoint",
        "head": git(root, "rev-parse", "HEAD"),
        "dirty": False,
    }
    (root / "local.txt").write_text("dirty\n", encoding="utf-8")
    dirty_snapshot = capture_worktree_snapshot(root)
    assert dirty_snapshot["dirty"] is True


def test_full_coordination_checkpoint_on_successful_run(coordination_repo: Path, tmp_path: Path):
    checkpoint_dir = tmp_path / "full-checkpoint-success"
    report = asyncio.run(run_full_development_coordination(
        run_id="dev-checkpoint-ok",
        repo_root=coordination_repo,
        branch=BRANCH,
        patch_provider=lambda task, context: app_patch(),
        finish_provider=finish_with_synced_remote,
        checkpoint_dir=checkpoint_dir,
    ))
    assert report.status == "success"
    saved = load_checkpoint(checkpoint_dir / "checkpoint.json")
    assert saved["event"]["kind"] == "run_complete"
    assert saved["run_id"] == "dev-checkpoint-ok"
    assert "plan" in saved
    assert saved["completed"]["pr_handoff"]["status"] == "success"
    assert_worktree_checkpoint(saved["worktree"], repo=coordination_repo, expected_branch=BRANCH)
    assert not (checkpoint_dir / "checkpoint.json.tmp").exists()


def test_full_coordination_checkpoint_survives_interrupted_run(
    coordination_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    checkpoint_dir = tmp_path / "full-checkpoint-interrupted"
    real_write = coordination_coordinator.write_execution_checkpoint

    def interrupt_after_scope_plan(path, report, **kwargs):
        real_write(path, report, **kwargs)
        if kwargs.get("event") == "task_complete" and kwargs.get("task_id") == "scope_plan":
            raise RunInterrupted()

    monkeypatch.setattr(
        coordination_coordinator,
        "write_execution_checkpoint",
        interrupt_after_scope_plan,
    )

    with pytest.raises(RunInterrupted):
        asyncio.run(run_full_development_coordination(
            run_id="dev-checkpoint-cut",
            repo_root=coordination_repo,
            branch=BRANCH,
            patch_provider=lambda task, context: app_patch(),
            finish_provider=finish_with_synced_remote,
            checkpoint_dir=checkpoint_dir,
        ))

    saved = load_checkpoint(checkpoint_dir / "checkpoint.json")
    assert saved["event"]["kind"] == "task_complete"
    assert saved["event"]["task_id"] == "scope_plan"
    assert saved["completed"]["branch_setup"]["status"] == "success"
    assert saved["completed"]["scope_plan"]["status"] == "success"
    assert "implement_change" not in saved["completed"]
    assert_worktree_checkpoint(saved["worktree"], repo=coordination_repo, expected_branch=BRANCH)