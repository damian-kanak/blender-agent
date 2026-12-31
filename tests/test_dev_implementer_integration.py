"""Git integration tests for predefined patch application (stage C4.1a)."""
import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult, invoke_task_agent
from blender_agent.development.agents.implementer import ImplementerAgent
from blender_agent.development.fingerprints import fingerprint_worktree_files
from blender_agent.development.patch import apply_predefined_patch
from blender_agent.development.providers import (
    IMPLEMENTER_TASK_ID,
    standard_development_workflow_plan,
    workflow_task_from_plan,
)
from blender_agent.development.specifications import DevelopmentError
from blender_agent.planning.task_graph import TaskSpec

TOOLS = Path(__file__).resolve().parents[1] / "tools"


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


@pytest.fixture
def dev_repo(tmp_path, monkeypatch):
    for field in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{field}_NAME", "Fixture")
        monkeypatch.setenv(f"GIT_{field}_EMAIL", "fixture@example.org")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "init", "--bare", str(tmp_path / "origin"))
    git(root, "remote", "add", "origin", str(tmp_path / "origin"))
    (root / "tools").symlink_to(TOOLS, target_is_directory=True)
    (root / ".gitignore").write_text("output/\n__pycache__/\n.pytest_cache/\n")
    src = root / "src"
    src.mkdir()
    (src / "app.py").write_text("print('hello')\n", encoding="utf-8")
    (root / "README.md").write_text("readme\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "base")
    git(root, "push", "-u", "origin", "main")
    branch = "experiment-19c-implementer"
    git(root, "switch", "-c", branch)
    path = root / f"docs/acceptance/{branch}.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"criteria":["patch ok"]}\n', encoding="utf-8")
    git(root, "add", path)
    git(root, "commit", "-m", "checklist")
    git(root, "commit", "--allow-empty", "-m", "implementation placeholder")
    return root


def implement_task(branch: str = "experiment-19c-implementer") -> TaskSpec:
    base = workflow_task_from_plan(standard_development_workflow_plan(branch), IMPLEMENTER_TASK_ID)
    return TaskSpec(
        task_id=base.task_id,
        kind=base.kind,
        component=base.component,
        instruction=base.instruction,
        dependencies=base.dependencies,
        specification={"allowed_paths": ["src/"], "max_loc_delta": 20},
        verification_criteria=base.verification_criteria,
    )


def implement_context(run_id: str, dev_repo: Path, branch: str = "experiment-19c-implementer") -> AgentExecutionContext:
    head = git(dev_repo, "rev-parse", "HEAD")
    return AgentExecutionContext(
        run_id,
        completed={
            "scope_plan": AgentExecutionResult(
                task_id="scope_plan",
                status="success",
                agent_id="dev-scope-planner",
                reason="plan_validated",
                outputs={"branch": branch, "head": head, "plan_id": "standard-dev-workflow"},
            )
        },
    )


def app_patch() -> str:
    return (
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1 +1 @@\n"
        "-print('hello')\n"
        "+print('world')\n"
    )


def test_implementer_applies_patch_on_clean_orchestrator_worktree(dev_repo):
    head = git(dev_repo, "rev-parse", "HEAD")
    agent = ImplementerAgent(
        dev_repo,
        patch_provider=lambda task, context: app_patch(),
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        implement_task(),
        implement_context("integration", dev_repo),
    ))
    assert result.status == "success"
    assert result.outputs["head"] == head
    assert result.outputs["files_touched"] == ["src/app.py"]
    assert result.outputs["file_fingerprints"] == fingerprint_worktree_files(dev_repo, ["src/app.py"])
    assert (dev_repo / "src" / "app.py").read_text(encoding="utf-8") == "print('world')\n"


def test_parent_escape_patch_is_rejected_before_mutation(dev_repo, tmp_path):
    outside = tmp_path / "secret.txt"
    outside.write_text("keep\n", encoding="utf-8")
    patch = (
        "diff --git a/../secret.txt b/../secret.txt\n"
        "--- a/../secret.txt\n"
        "+++ b/../secret.txt\n"
        "@@ -1 +1 @@\n"
        "-keep\n"
        "+pwned\n"
    )
    with pytest.raises(DevelopmentError, match="unsafe_patch_path"):
        apply_predefined_patch(
            dev_repo,
            patch,
            allowed_paths=["src/", "../"],
            max_loc_delta=20,
        )
    assert outside.read_text(encoding="utf-8") == "keep\n"
    assert git(dev_repo, "status", "--porcelain") == ""


def test_git_dir_patch_is_rejected_before_mutation(dev_repo):
    config_before = (dev_repo / ".git" / "config").read_text(encoding="utf-8")
    patch = (
        "diff --git a/.git/config b/.git/config\n"
        "--- a/.git/config\n"
        "+++ b/.git/config\n"
        "@@ -1 +1 @@\n"
        "-[core]\n"
        "+[core]\n"
        "+evil = true\n"
    )
    agent = ImplementerAgent(
        dev_repo,
        patch_provider=lambda task, context: patch,
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        implement_task(),
        implement_context("integration", dev_repo),
    ))
    assert result.status == "failed"
    assert result.reason == "unsafe_patch_path"
    assert (dev_repo / ".git" / "config").read_text(encoding="utf-8") == config_before


def test_symlink_target_is_rejected_before_mutation(dev_repo, tmp_path):
    outside = tmp_path / "outside.py"
    outside.write_text("print('hello')\n", encoding="utf-8")
    target = dev_repo / "src" / "app.py"
    target.unlink()
    target.symlink_to(outside)
    git(dev_repo, "add", "src/app.py")
    git(dev_repo, "commit", "-m", "symlink")
    patch = app_patch()
    with pytest.raises(DevelopmentError, match="symlink_path"):
        apply_predefined_patch(
            dev_repo,
            patch,
            allowed_paths=["src/"],
            max_loc_delta=20,
        )
    assert outside.read_text(encoding="utf-8") == "print('hello')\n"
    assert target.is_symlink()


def test_dirty_worktree_blocks_implementer(dev_repo):
    (dev_repo / "src" / "app.py").write_text("print('dirty')\n", encoding="utf-8")
    agent = ImplementerAgent(
        dev_repo,
        patch_provider=lambda task, context: app_patch(),
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        implement_task(),
        implement_context("integration", dev_repo),
    ))
    assert result.status == "failed"
    assert result.reason == "dirty_worktree"
    assert (dev_repo / "src" / "app.py").read_text(encoding="utf-8") == "print('dirty')\n"


def test_checklist_modification_is_rejected_before_mutation(dev_repo):
    branch = "experiment-19c-implementer"
    checklist = dev_repo / f"docs/acceptance/{branch}.json"
    original = checklist.read_text(encoding="utf-8")
    patch = (
        f"diff --git a/docs/acceptance/{branch}.json b/docs/acceptance/{branch}.json\n"
        f"--- a/docs/acceptance/{branch}.json\n"
        f"+++ b/docs/acceptance/{branch}.json\n"
        "@@ -1 +1 @@\n"
        '-{"criteria":["patch ok"]}\n'
        '+{"criteria":["changed"]}\n'
    )
    agent = ImplementerAgent(
        dev_repo,
        patch_provider=lambda task, context: patch,
    )
    task = implement_task()
    task = TaskSpec(
        task_id=task.task_id,
        kind=task.kind,
        component=task.component,
        instruction=task.instruction,
        dependencies=task.dependencies,
        specification={"allowed_paths": ["src/", "docs/"], "max_loc_delta": 20},
        verification_criteria=task.verification_criteria,
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        task,
        implement_context("integration", dev_repo, branch=branch),
    ))
    assert result.status == "failed"
    assert result.reason == "protected_checklist_path"
    assert checklist.read_text(encoding="utf-8") == original
    assert git(dev_repo, "status", "--porcelain") == ""
    assert git(dev_repo, "rev-parse", "HEAD")


def test_non_applying_patch_leaves_worktree_clean(dev_repo):
    patch = (
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1 +1 @@\n"
        "-print('missing')\n"
        "+print('world')\n"
    )
    with pytest.raises(DevelopmentError, match="patch_does_not_apply"):
        apply_predefined_patch(
            dev_repo,
            patch,
            allowed_paths=["src/"],
            max_loc_delta=20,
        )
    assert (dev_repo / "src" / "app.py").read_text(encoding="utf-8") == "print('hello')\n"
    assert git(dev_repo, "status", "--porcelain") == ""


def test_standalone_smoke_demo_uses_disposable_repository():
    smoke = Path(__file__).resolve().parents[1] / "examples" / "implementer_patch_smoke.py"
    completed = subprocess.run(
        [sys.executable, str(smoke)],
        cwd=Path(__file__).resolve().parents[1],
        text=True,
        capture_output=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert '"status":"ok"' in completed.stdout
    assert '"committed":false' in completed.stdout
