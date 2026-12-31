"""Worktree continuity between development agents (Experiment 19C C5.3a)."""
import asyncio
import os
import subprocess
from pathlib import Path

import pytest

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult, invoke_task_agent
from blender_agent.development.agents.commit import CommitAgent
from blender_agent.development.agents.implementer import ImplementerAgent
from blender_agent.development.agents.scope_planner import ScopePlannerAgent
from blender_agent.development.agents.test_runner import RunTestsAgent
from blender_agent.development.providers import (
    COMMIT_TASK_ID,
    IMPLEMENTER_TASK_ID,
    standard_development_workflow_plan,
    workflow_task_from_plan,
)
from blender_agent.development.worktree_continuity import continuity_drift, verify_prior_stage_continuity

BRANCH = "experiment-19c-development-coordination"
HEAD = "abc123" * 5 + "abcd"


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
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("print('hello')\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "base")
    return root


def branch_setup_result(*, branch: str = BRANCH, head: str) -> AgentExecutionResult:
    return AgentExecutionResult(
        task_id="branch_setup",
        status="success",
        agent_id="dev-branch-setup",
        reason="branch_ready",
        outputs={"branch": branch, "head": head, "checklist_path": f"docs/acceptance/{branch}.json"},
    )


def status_report(*, branch: str = BRANCH, head: str, dirty: bool = False):
    return {
        "operation": "status",
        "status": "ok",
        "after": {
            "branch": branch,
            "commit": head,
            "dirty": dirty,
            "issues": [],
            "evidence": {"tests": {"status": "current", "commit": head, "result": "passed"}},
        },
    }


def test_continuity_drift_detects_branch_and_head_changes():
    assert continuity_drift(
        expected_branch=BRANCH,
        expected_head=HEAD,
        actual_branch=BRANCH,
        actual_head=HEAD,
    ) is None
    reason, outputs = continuity_drift(
        expected_branch=BRANCH,
        expected_head=HEAD,
        actual_branch="main",
        actual_head=HEAD,
    )
    assert reason == "checkout_changed"
    assert outputs["actual_branch"] == "main"


def test_implementer_blocks_checkout_drift_before_patch(git_repo: Path):
    recorded_head = git(git_repo, "rev-parse", "HEAD")
    git(git_repo, "switch", "-c", "other-branch")

    agent = ImplementerAgent(
        git_repo,
        status_provider=lambda **kwargs: status_report(branch="other-branch", head=git(git_repo, "rev-parse", "HEAD")),
        patch_provider=lambda task, context: "",
    )
    task = workflow_task_from_plan(standard_development_workflow_plan(BRANCH), IMPLEMENTER_TASK_ID)
    context = AgentExecutionContext(
        "run",
        completed={
            "scope_plan": AgentExecutionResult(
                task_id="scope_plan",
                status="success",
                agent_id="dev-scope-planner",
                reason="plan_validated",
                outputs={"branch": BRANCH, "head": recorded_head, "plan_id": "standard-dev-workflow"},
            )
        },
    )
    result = asyncio.run(invoke_task_agent(agent, task, context))
    assert result.status == "failed"
    assert result.reason == "checkout_changed"
    assert result.outputs["expected_branch"] == BRANCH


def test_scope_planner_blocks_live_checkout_drift(git_repo: Path):
    recorded_head = git(git_repo, "rev-parse", "HEAD")
    git(git_repo, "commit", "--allow-empty", "-m", "advance")

    agent = ScopePlannerAgent(repo_root=git_repo)
    task = workflow_task_from_plan(standard_development_workflow_plan(BRANCH), "scope_plan")
    context = AgentExecutionContext(
        "scope",
        completed={"branch_setup": branch_setup_result(branch=BRANCH, head=recorded_head)},
    )
    result = asyncio.run(invoke_task_agent(agent, task, context))
    assert result.status == "failed"
    assert result.reason == "checkout_changed"


def test_test_runner_blocks_checkout_drift_before_tests(git_repo: Path):
    head = git(git_repo, "rev-parse", "HEAD")
    drift = verify_prior_stage_continuity(
        git_repo,
        AgentExecutionContext(
            "run",
            completed={
                COMMIT_TASK_ID: AgentExecutionResult(
                    task_id=COMMIT_TASK_ID,
                    status="success",
                    agent_id="dev-commit",
                    reason="committed",
                    outputs={"branch": BRANCH, "commit": head},
                )
            },
        ),
        COMMIT_TASK_ID,
        prior_agent_id="dev-commit",
        head_keys=("commit", "head"),
        worktree={"branch": "main", "head": head},
    )
    assert drift is not None
    assert drift[0] == "checkout_changed"

    agent = RunTestsAgent(
        git_repo,
        status_provider=lambda **kwargs: status_report(branch="main", head=head),
        test_provider=lambda _root: pytest.fail("tests should not run"),
    )
    task = workflow_task_from_plan(standard_development_workflow_plan(BRANCH), "run_tests")
    context = AgentExecutionContext(
        "run",
        completed={
            COMMIT_TASK_ID: AgentExecutionResult(
                task_id=COMMIT_TASK_ID,
                status="success",
                agent_id="dev-commit",
                reason="committed",
                outputs={"branch": BRANCH, "commit": head},
            )
        },
    )
    result = asyncio.run(invoke_task_agent(agent, task, context))
    assert result.status == "failed"
    assert result.reason == "checkout_changed"