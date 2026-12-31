"""Development coordination checkpoints with worktree snapshots (Experiment 19C C6)."""
from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from blender_agent.development.worktree_continuity import read_git_snapshot


def capture_worktree_snapshot(repo_root: Path) -> dict[str, Any]:
    """Record branch, HEAD and whether the worktree is clean at a checkpoint boundary."""
    branch, head = read_git_snapshot(repo_root)
    porcelain = subprocess.check_output(
        ["git", "status", "--porcelain"],
        cwd=repo_root,
        text=True,
    )
    return {
        "branch": branch,
        "head": head,
        "dirty": bool(porcelain.strip()),
    }


def worktree_checkpoint_provider(repo_root: Path) -> Callable[[], dict[str, Any]]:
    """Return a coordinator checkpoint provider bound to a development repository."""

    def provider() -> dict[str, Any]:
        return capture_worktree_snapshot(repo_root)

    return provider