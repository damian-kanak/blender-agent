"""Partial development workflow via 19B coordinator (Experiment 19C stage C5.3)."""
import asyncio
import json
import os
import subprocess
from pathlib import Path

import pytest

from blender_agent.coordination.contracts import AgentExecutionContext
from blender_agent.development.coordination import (
    PARTIAL_COORDINATION_TASK_IDS,
    partial_workflow_execution_metadata,
    run_partial_development_coordination,
    verify_partial_workflow_continuity,
)
from blender_agent.development.specifications import DevelopmentError

TOOLS = Path(__file__).resolve().parents[1] / "tools"
BRANCH = "experiment-19c-partial-coord"


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


@pytest.fixture
def coordination_repo(tmp_path, monkeypatch):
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
    (root / "test_app_output.py").write_text(
        "import subprocess\n"
        "import sys\n"
        "from pathlib import Path\n\n\n"
        "def test_app_prints_expected_line():\n"
        "    out = subprocess.check_output([sys.executable, 'src/app.py'], cwd=Path(__file__).resolve().parent, text=True)\n"
        "    assert out.strip() == 'world'\n",
        encoding="utf-8",
    )
    src = root / "src"
    src.mkdir()
    (src / "app.py").write_text("print('hello')\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "base")
    git(root, "push", "-u", "origin", "main")
    git(root, "switch", "-c", BRANCH)
    checklist = root / f"docs/acceptance/{BRANCH}.json"
    checklist.parent.mkdir(parents=True)
    checklist.write_text('{"criteria":["partial workflow ok"]}\n', encoding="utf-8")
    git(root, "add", checklist)
    git(root, "commit", "-m", "Define experiment acceptance criteria")
    git(root, "commit", "--allow-empty", "-m", "implementation placeholder")
    return root


def app_patch() -> str:
    return (
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1 +1 @@\n"
        "-print('hello')\n"
        "+print('world')\n"
    )


def test_partial_coordination_runs_branch_through_tests(coordination_repo: Path):
    base_head = git(coordination_repo, "rev-parse", "HEAD")

    def patch_provider(task, context):
        return app_patch()

    report = asyncio.run(run_partial_development_coordination(
        run_id="partial-success",
        repo_root=coordination_repo,
        branch=BRANCH,
        patch_provider=patch_provider,
    ))
    assert report.status == "success"
    assert report.execution_order == list(PARTIAL_COORDINATION_TASK_IDS)
    continuity = verify_partial_workflow_continuity(report, expected_branch=BRANCH)
    assert continuity["branch"] == BRANCH
    assert continuity["implement_head"] == base_head
    assert continuity["commit"] == git(coordination_repo, "rev-parse", "HEAD")
    assert continuity["tests_head"] == continuity["commit"]
    assert continuity["acceptance_claimed"] is False
    assert (coordination_repo / "src" / "app.py").read_text(encoding="utf-8") == "print('world')\n"
    evidence = json.loads((coordination_repo / "output/evidence/tests.json").read_text(encoding="utf-8"))
    assert evidence["commit"] == continuity["commit"]
    assert evidence["result"] == "passed"


def test_partial_coordination_propagates_implementer_failure(coordination_repo: Path):
    def patch_provider(task, context):
        raise DevelopmentError("patch_blocked")

    report = asyncio.run(run_partial_development_coordination(
        run_id="partial-failure",
        repo_root=coordination_repo,
        branch=BRANCH,
        patch_provider=patch_provider,
    ))
    assert report.status == "failed"
    assert report.outcomes["branch_setup"].status == "success"
    assert report.outcomes["scope_plan"].status == "success"
    assert report.outcomes["implement_change"].status == "failed"
    assert report.outcomes["commit_change"].status == "skipped"
    assert report.outcomes["run_tests"].status == "skipped"
    assert report.outcomes["commit_change"].blocked_by == ("implement_change",)
    assert report.outcomes["run_tests"].blocked_by == ("commit_change",)
    with pytest.raises(DevelopmentError, match="partial_workflow_not_successful"):
        verify_partial_workflow_continuity(report, expected_branch=BRANCH)


def test_partial_coordination_metadata_is_not_full_acceptance():
    meta = partial_workflow_execution_metadata()
    assert meta["workflow_mode"] == "partial"
    assert meta["acceptance_claimed"] is False
    assert meta["stages"] == list(PARTIAL_COORDINATION_TASK_IDS)


def test_partial_coordination_blocks_checkout_drift_before_implement_patch(coordination_repo: Path):
    from blender_agent.coordination.contracts import invoke_task_agent
    from blender_agent.development.agents import BranchSetupAgent, ImplementerAgent
    from blender_agent.development.agents.scope_planner import ScopePlannerAgent
    from blender_agent.development.providers import standard_development_workflow_plan, workflow_task_from_plan

    plan = standard_development_workflow_plan(BRANCH)
    setup = asyncio.run(invoke_task_agent(
        BranchSetupAgent(coordination_repo),
        workflow_task_from_plan(plan, "branch_setup"),
        AgentExecutionContext("setup"),
    ))
    assert setup.status == "success"
    scope = asyncio.run(invoke_task_agent(
        ScopePlannerAgent(repo_root=coordination_repo),
        workflow_task_from_plan(plan, "scope_plan"),
        AgentExecutionContext("scope", completed={"branch_setup": setup}),
    ))
    assert scope.status == "success"
    git(coordination_repo, "commit", "--allow-empty", "-m", "drift before implement")

    implement = asyncio.run(invoke_task_agent(
        ImplementerAgent(coordination_repo, patch_provider=lambda task, context: app_patch()),
        workflow_task_from_plan(plan, "implement_change"),
        AgentExecutionContext("implement", completed={"scope_plan": scope}),
    ))
    assert implement.status == "failed"
    assert implement.reason == "checkout_changed"
    assert (coordination_repo / "src" / "app.py").read_text(encoding="utf-8") == "print('hello')\n"