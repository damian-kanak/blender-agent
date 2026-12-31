"""Git integration tests for branch setup checklist ancestry."""
import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest

from blender_agent.coordination.contracts import AgentExecutionContext, invoke_task_agent
from blender_agent.development.agents.branch_setup import BranchSetupAgent
from blender_agent.development.checklist import verify_checklist_ancestry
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
    (root / ".gitignore").write_text("output/\n")
    (root / "test_example.py").write_text("def test_example(): assert True\n")
    git(root, "add", ".")
    git(root, "commit", "-m", "base")
    git(root, "push", "-u", "origin", "main")
    return root


def branch_task(branch: str) -> TaskSpec:
    checklist = f"docs/acceptance/{branch}.json"
    return TaskSpec(
        task_id="branch_setup",
        kind="setup",
        component="branch",
        instruction="Confirm branch and checklist.",
        dependencies=(),
        specification={"branch_name": branch, "checklist_path": checklist},
        verification_criteria=("branch_matches", "checklist_present"),
    )


def test_fresh_branch_with_checklist_only_passes_branch_setup(dev_repo):
    branch = "experiment-19c-fresh"
    git(dev_repo, "switch", "-c", branch)
    path = dev_repo / f"docs/acceptance/{branch}.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"criteria":["graph ok"]}\n', encoding="utf-8")
    git(dev_repo, "add", path)
    git(dev_repo, "commit", "-m", "Define experiment acceptance criteria")
    head = git(dev_repo, "rev-parse", "HEAD")
    main = git(dev_repo, "rev-parse", "origin/main")

    verify_checklist_ancestry(
        dev_repo, branch=branch, head=head, main=main,
        require_implementation=False,
    )
    agent = BranchSetupAgent(dev_repo)
    result = asyncio.run(invoke_task_agent(
        agent,
        branch_task(branch),
        AgentExecutionContext("integration"),
    ))
    assert result.status == "success"
    assert result.outputs["checklist_commit"] == head


def test_finish_still_requires_implementation_after_checklist_only(dev_repo):
    branch = "experiment-19c-finish-gate"
    git(dev_repo, "switch", "-c", branch)
    path = dev_repo / f"docs/acceptance/{branch}.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"criteria":["later work"]}\n', encoding="utf-8")
    git(dev_repo, "add", path)
    git(dev_repo, "commit", "-m", "checklist")
    head = git(dev_repo, "rev-parse", "HEAD")
    main = git(dev_repo, "rev-parse", "origin/main")

    sys.path.insert(0, str(TOOLS))
    import development

    with pytest.raises(development.Blocked, match="implementation_missing"):
        development.committed_checklist(dev_repo, branch, main, head, require_implementation=True)


def test_late_checklist_history_rejected(dev_repo):
    branch = "experiment-19c-late"
    git(dev_repo, "switch", "-c", branch)
    git(dev_repo, "commit", "--allow-empty", "-m", "work before checklist")
    path = dev_repo / f"docs/acceptance/{branch}.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"criteria":["late"]}\n', encoding="utf-8")
    git(dev_repo, "add", path)
    git(dev_repo, "commit", "-m", "checklist late")
    head = git(dev_repo, "rev-parse", "HEAD")
    main = git(dev_repo, "rev-parse", "origin/main")

    agent = BranchSetupAgent(dev_repo)
    result = asyncio.run(invoke_task_agent(
        agent,
        branch_task(branch),
        AgentExecutionContext("integration"),
    ))
    assert result.status == "failed"
    assert result.reason == "checklist_must_be_first_commit"