"""Branch setup TaskAgent (Experiment 19C stage C3.1)."""
import asyncio
from pathlib import Path

import pytest

from blender_agent.coordination.contracts import AgentExecutionContext, invoke_task_agent
from blender_agent.development.agents.branch_setup import BranchSetupAgent
from blender_agent.development.specifications import DevelopmentError
from blender_agent.development.providers import standard_development_workflow_plan, workflow_task_from_plan
from blender_agent.planning.task_graph import TaskSpec

BRANCH = "experiment-19c-development-coordination"
CHECKLIST = f"docs/acceptance/{BRANCH}.json"
HEAD = "da4e3d9e95ee972b6e9c8c187bca6171146086ba"
MAIN = "cf7744d65918963dddcefee39cd5af92e43f31fb"


def branch_task() -> TaskSpec:
    return workflow_task_from_plan(standard_development_workflow_plan(BRANCH), "branch_setup")


def status_report(*, branch: str = BRANCH, dirty: bool = False, issues=None):
    return {
        "operation": "status",
        "status": "ok",
        "after": {
            "branch": branch,
            "commit": HEAD,
            "dirty": dirty,
            "issues": list(issues or []),
        },
    }


def test_branch_setup_succeeds_when_branch_clean_and_checklist_valid(tmp_path: Path):
    calls = []

    def checklist_verifier(_root, *, branch, head, main, expected_path):
        calls.append((branch, head, main, expected_path))
        return {"checklist_commit": "72fecb7", "criteria": ["a"], "checklist_path": expected_path}

    agent = BranchSetupAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(),
        checklist_verifier=checklist_verifier,
        main_resolver=lambda _root: MAIN,
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        branch_task(),
        AgentExecutionContext(run_id="dev-setup"),
    ))
    assert result.status == "success"
    assert result.outputs["verification"]["branch_matches"] is True
    assert result.outputs["verification"]["checklist_present"] is True
    assert calls == [(BRANCH, HEAD, MAIN, CHECKLIST)]


def test_branch_setup_rejects_wrong_branch(tmp_path: Path):
    agent = BranchSetupAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(branch="main"),
        checklist_verifier=lambda *a, **k: {"checklist_commit": "x", "criteria": [], "checklist_path": CHECKLIST},
        main_resolver=lambda _root: MAIN,
    )
    result = asyncio.run(invoke_task_agent(agent, branch_task(), AgentExecutionContext("r")))
    assert result.status == "failed"
    assert result.reason == "branch_mismatch"


def test_branch_setup_rejects_unknown_worktree_status(tmp_path: Path):
    agent = BranchSetupAgent(
        tmp_path,
        status_provider=lambda **kwargs: {
            "status": "ok",
            "after": {"branch": BRANCH, "commit": HEAD, "dirty": None, "issues": []},
        },
        checklist_verifier=lambda *a, **k: {"checklist_commit": "x", "criteria": [], "checklist_path": CHECKLIST},
        main_resolver=lambda _root: MAIN,
    )
    result = asyncio.run(invoke_task_agent(agent, branch_task(), AgentExecutionContext("r")))
    assert result.status == "failed"
    assert result.reason == "worktree_status_unknown"


def test_branch_setup_rejects_dirty_worktree(tmp_path: Path):
    agent = BranchSetupAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(dirty=True, issues=["dirty_worktree"]),
        checklist_verifier=lambda *a, **k: {"checklist_commit": "x", "criteria": [], "checklist_path": CHECKLIST},
        main_resolver=lambda _root: MAIN,
    )
    result = asyncio.run(invoke_task_agent(agent, branch_task(), AgentExecutionContext("r")))
    assert result.status == "failed"
    assert result.reason == "dirty_worktree"


def test_branch_setup_rejects_missing_checklist(tmp_path: Path):
    agent = BranchSetupAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(),
        checklist_verifier=lambda *a, **k: (_ for _ in ()).throw(DevelopmentError("checklist_missing")),
        main_resolver=lambda _root: MAIN,
    )
    result = asyncio.run(invoke_task_agent(agent, branch_task(), AgentExecutionContext("r")))
    assert result.status == "failed"
    assert result.reason == "checklist_missing"


def test_branch_setup_rejects_invalid_checklist_ancestry(tmp_path: Path):
    agent = BranchSetupAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(),
        checklist_verifier=lambda *a, **k: (_ for _ in ()).throw(DevelopmentError("invalid_checklist")),
        main_resolver=lambda _root: MAIN,
    )
    result = asyncio.run(invoke_task_agent(agent, branch_task(), AgentExecutionContext("r")))
    assert result.status == "failed"
    assert result.reason == "invalid_checklist"