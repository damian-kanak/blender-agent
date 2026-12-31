"""Implementer TaskAgent (Experiment 19C stage C4.1a)."""
import asyncio
import os
import subprocess
from pathlib import Path

import pytest

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult, invoke_task_agent
from blender_agent.development.agents.implementer import ImplementerAgent
from blender_agent.development.fingerprints import fingerprint_worktree_files
from blender_agent.development.patch import inspect_unified_diff, validate_patch_against_scope
from blender_agent.development.providers import (
    IMPLEMENTER_TASK_ID,
    standard_development_workflow_plan,
    workflow_task_from_plan,
)
from blender_agent.development.specifications import DevelopmentError
from blender_agent.planning.task_graph import TaskSpec

BRANCH = "experiment-19c-development-coordination"
HEAD = "da4e3d9e95ee972b6e9c8c187bca6171146086ba"


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


@pytest.fixture
def git_repo(tmp_path, monkeypatch):
    for field in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{field}_NAME", "Fixture")
        monkeypatch.setenv(f"GIT_{field}_EMAIL", "fixture@example.org")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-b", BRANCH)
    src = root / "src"
    src.mkdir()
    (src / "app.py").write_text("print('hello')\n", encoding="utf-8")
    (root / "README.md").write_text("readme\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "base")
    return root


def implement_task(*, allowed_paths=None, max_loc_delta=20) -> TaskSpec:
    base = workflow_task_from_plan(standard_development_workflow_plan(BRANCH), IMPLEMENTER_TASK_ID)
    return TaskSpec(
        task_id=base.task_id,
        kind=base.kind,
        component=base.component,
        instruction=base.instruction,
        dependencies=base.dependencies,
        specification={
            "allowed_paths": list(allowed_paths or ["src/"]),
            "max_loc_delta": max_loc_delta,
        },
        verification_criteria=base.verification_criteria,
    )


def implement_context(run_id: str, git_repo: Path) -> AgentExecutionContext:
    head = git(git_repo, "rev-parse", "HEAD")
    return AgentExecutionContext(
        run_id,
        completed={
            "scope_plan": AgentExecutionResult(
                task_id="scope_plan",
                status="success",
                agent_id="dev-scope-planner",
                reason="plan_validated",
                outputs={
                    "branch": BRANCH,
                    "head": head,
                    "plan_id": "standard-dev-workflow",
                },
            )
        },
    )


def status_report(*, branch: str = BRANCH, dirty: bool = False, issues=None, head: str | None = None):
    return {
        "operation": "status",
        "status": "ok",
        "after": {
            "branch": branch,
            "commit": head or HEAD,
            "dirty": dirty,
            "issues": list(issues or []),
        },
    }


def app_patch() -> str:
    return (
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1 +1 @@\n"
        "-print('hello')\n"
        "+print('world')\n"
    )


def test_implementer_applies_predefined_patch(git_repo: Path):
    head = git(git_repo, "rev-parse", "HEAD")
    agent = ImplementerAgent(
        git_repo,
        status_provider=lambda **kwargs: status_report(head=head),
        patch_provider=lambda task, context: app_patch(),
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        implement_task(),
        implement_context("dev-implement", git_repo),
    ))
    assert result.status == "success"
    assert result.outputs["files_touched"] == ["src/app.py"]
    assert result.outputs["file_fingerprints"] == fingerprint_worktree_files(git_repo, ["src/app.py"])
    assert result.outputs["diff_stat"]["loc_delta"] == 2
    assert result.outputs["verification"]["changes_within_scope"] is True
    assert (git_repo / "src" / "app.py").read_text(encoding="utf-8") == "print('world')\n"
    assert git(git_repo, "rev-parse", "HEAD") == head


def test_implementer_rejects_path_outside_scope_before_mutation(git_repo: Path):
    original = (git_repo / "README.md").read_text(encoding="utf-8")
    patch = (
        "diff --git a/README.md b/README.md\n"
        "--- a/README.md\n"
        "+++ b/README.md\n"
        "@@ -1 +1 @@\n"
        "-readme\n"
        "+changed\n"
    )
    agent = ImplementerAgent(
        git_repo,
        status_provider=lambda **kwargs: status_report(head=git(git_repo, "rev-parse", "HEAD")),
        patch_provider=lambda task, context: patch,
    )
    result = asyncio.run(invoke_task_agent(agent, implement_task(), implement_context("r", git_repo)))
    assert result.status == "failed"
    assert result.reason == "path_outside_scope"
    assert (git_repo / "README.md").read_text(encoding="utf-8") == original
    assert git(git_repo, "status", "--porcelain") == ""


def test_implementer_rejects_loc_delta_before_mutation(git_repo: Path):
    original = (git_repo / "src" / "app.py").read_text(encoding="utf-8")
    agent = ImplementerAgent(
        git_repo,
        status_provider=lambda **kwargs: status_report(head=git(git_repo, "rev-parse", "HEAD")),
        patch_provider=lambda task, context: app_patch(),
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        implement_task(max_loc_delta=1),
        implement_context("r", git_repo),
    ))
    assert result.status == "failed"
    assert result.reason == "loc_delta_exceeded"
    assert (git_repo / "src" / "app.py").read_text(encoding="utf-8") == original
    assert git(git_repo, "status", "--porcelain") == ""


def test_implementer_rejects_dirty_worktree(git_repo: Path):
    (git_repo / "src" / "app.py").write_text("print('dirty')\n", encoding="utf-8")
    agent = ImplementerAgent(
        git_repo,
        status_provider=lambda **kwargs: status_report(dirty=True, issues=["dirty_worktree"]),
        patch_provider=lambda task, context: app_patch(),
    )
    result = asyncio.run(invoke_task_agent(agent, implement_task(), implement_context("r", git_repo)))
    assert result.status == "failed"
    assert result.reason == "dirty_worktree"
    assert (git_repo / "src" / "app.py").read_text(encoding="utf-8") == "print('dirty')\n"


def test_implementer_requires_predefined_patch(git_repo: Path):
    agent = ImplementerAgent(
        git_repo,
        status_provider=lambda **kwargs: status_report(head=git(git_repo, "rev-parse", "HEAD")),
    )
    result = asyncio.run(invoke_task_agent(agent, implement_task(), implement_context("r", git_repo)))
    assert result.status == "failed"
    assert result.reason == "patch_required"
    assert git(git_repo, "status", "--porcelain") == ""


def test_inspect_rejects_parent_directory_escape():
    patch = (
        "diff --git a/../secret.txt b/../secret.txt\n"
        "--- a/../secret.txt\n"
        "+++ b/../secret.txt\n"
        "@@ -1 +1 @@\n"
        "-old\n"
        "+new\n"
    )
    with pytest.raises(DevelopmentError, match="unsafe_patch_path"):
        inspect_unified_diff(patch)


def test_git_stats_reject_prefix_stripped_path_outside_scope(git_repo: Path):
    (git_repo / "app.py").write_text("print('root')\n", encoding="utf-8")
    git(git_repo, "add", "app.py")
    git(git_repo, "commit", "-m", "root file")
    original_root = (git_repo / "app.py").read_text(encoding="utf-8")
    original_src = (git_repo / "src" / "app.py").read_text(encoding="utf-8")
    patch = (
        "--- src/app.py\n"
        "+++ src/app.py\n"
        "@@ -1 +1 @@\n"
        "-print('hello')\n"
        "+print('world')\n"
    )
    inspection = inspect_unified_diff(patch, repo_root=git_repo)
    assert inspection.files == ("app.py",)
    agent = ImplementerAgent(
        git_repo,
        status_provider=lambda **kwargs: status_report(head=git(git_repo, "rev-parse", "HEAD")),
        patch_provider=lambda task, context: patch,
    )
    result = asyncio.run(invoke_task_agent(agent, implement_task(), implement_context("r", git_repo)))
    assert result.status == "failed"
    assert result.reason == "path_outside_scope"
    assert (git_repo / "app.py").read_text(encoding="utf-8") == original_root
    assert (git_repo / "src" / "app.py").read_text(encoding="utf-8") == original_src
    assert git(git_repo, "status", "--porcelain") == ""


def test_git_stats_ignore_header_like_hunk_content(git_repo: Path):
    patch = (
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1 +1,4 @@\n"
        " print('hello')\n"
        "+diff --git a/README.md b/README.md\n"
        "+--- a/README.md\n"
        "++++ b/README.md\n"
    )
    inspection = inspect_unified_diff(patch, repo_root=git_repo)
    assert inspection.files == ("src/app.py",)
    assert inspection.insertions == 3
    assert inspection.deletions == 0
    assert inspection.loc_delta == 3
    agent = ImplementerAgent(
        git_repo,
        status_provider=lambda **kwargs: status_report(head=git(git_repo, "rev-parse", "HEAD")),
        patch_provider=lambda task, context: patch,
    )
    result = asyncio.run(invoke_task_agent(agent, implement_task(), implement_context("r", git_repo)))
    assert result.status == "success"
    assert result.outputs["files_touched"] == ["src/app.py"]
    assert result.outputs["diff_stat"]["loc_delta"] == 3
    assert (git_repo / "README.md").read_text(encoding="utf-8") == "readme\n"


def test_validate_rejects_git_internal_path(git_repo: Path):
    inspection = inspect_unified_diff(
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1 +1 @@\n"
        "-print('hello')\n"
        "+print('world')\n"
    )
    with pytest.raises(DevelopmentError, match="unsafe_patch_path"):
        validate_patch_against_scope(
            inspection,
            allowed_paths=[".git/"],
            max_loc_delta=20,
            repo_root=git_repo,
        )
