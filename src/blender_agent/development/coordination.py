"""Coordinator wiring for partial development workflow execution (Experiment 19C C5.3)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from blender_agent.coordination.coordinator import run_coordinated_tasks
from blender_agent.coordination.contracts import TaskAgent
from blender_agent.coordination.models import CoordinationRunReport
from blender_agent.development.agents import (
    BranchSetupAgent,
    CommitAgent,
    ImplementerAgent,
    RunTestsAgent,
)
from blender_agent.development.agents.scope_planner import ScopePlannerAgent
from blender_agent.development.providers import workflow_task_from_plan, standard_development_workflow_plan
from blender_agent.development.specifications import DevelopmentError
from blender_agent.planning.task_graph import TaskSpec

PARTIAL_COORDINATION_TASK_IDS = (
    "branch_setup",
    "scope_plan",
    "implement_change",
    "commit_change",
    "run_tests",
)


def partial_coordination_tasks(branch: str) -> list[TaskSpec]:
    """Return the prefix of the standard plan executed under the coordinator in C5.3."""
    plan = standard_development_workflow_plan(branch)
    return [workflow_task_from_plan(plan, task_id) for task_id in PARTIAL_COORDINATION_TASK_IDS]


def build_development_agents(
    repo_root: Path,
    *,
    patch_provider: Callable[..., str],
    test_provider: Callable[[Path], dict[str, Any]] | None = None,
) -> list[TaskAgent]:
    return [
        BranchSetupAgent(repo_root),
        ScopePlannerAgent(repo_root=repo_root),
        ImplementerAgent(repo_root, patch_provider=patch_provider),
        CommitAgent(repo_root),
        RunTestsAgent(repo_root, test_provider=test_provider),
    ]


def partial_workflow_execution_metadata() -> dict[str, Any]:
    return {
        "workflow_mode": "partial",
        "stages": list(PARTIAL_COORDINATION_TASK_IDS),
        "acceptance_claimed": False,
        "note": "Partial development coordination only; not full acceptance or finish.",
    }


def verify_partial_workflow_continuity(
    report: CoordinationRunReport,
    *,
    expected_branch: str,
) -> dict[str, Any]:
    """Check branch and commit continuity across successful partial stages."""
    if report.status != "success":
        raise DevelopmentError("partial_workflow_not_successful")

    setup = _require_success(report, "branch_setup")
    scope = _require_success(report, "scope_plan")
    implement = _require_success(report, "implement_change")
    commit = _require_success(report, "commit_change")
    tests = _require_success(report, "run_tests")

    branch = setup.outputs.get("branch")
    if branch != expected_branch:
        raise DevelopmentError("branch_continuity_broken")

    for stage in (scope, implement, commit, tests):
        if stage.outputs.get("branch") not in (None, branch, expected_branch):
            raise DevelopmentError("branch_continuity_broken")

    implement_head = implement.outputs.get("head")
    previous_head = commit.outputs.get("previous_head")
    commit_sha = commit.outputs.get("commit")
    tests_head = tests.outputs.get("head")

    if not isinstance(implement_head, str) or not implement_head:
        raise DevelopmentError("implement_head_missing")
    if previous_head != implement_head:
        raise DevelopmentError("commit_previous_head_mismatch")
    if not isinstance(commit_sha, str) or commit_sha == implement_head:
        raise DevelopmentError("commit_head_not_advanced")
    if tests_head != commit_sha:
        raise DevelopmentError("tests_head_mismatch")

    return {
        "branch": branch,
        "implement_head": implement_head,
        "commit": commit_sha,
        "tests_head": tests_head,
        **partial_workflow_execution_metadata(),
    }


def _require_success(report: CoordinationRunReport, task_id: str):
    outcome = report.outcomes.get(task_id)
    if outcome is None or outcome.status != "success" or outcome.result is None:
        raise DevelopmentError(f"stage_not_successful:{task_id}")
    return outcome.result


async def run_partial_development_coordination(
    *,
    run_id: str,
    repo_root: Path,
    branch: str,
    patch_provider: Callable[..., str],
    test_provider: Callable[[Path], dict[str, Any]] | None = None,
) -> CoordinationRunReport:
    """Run branch → scope → implement → commit → tests through the 19B coordinator."""
    return await run_coordinated_tasks(
        run_id=run_id,
        tasks=partial_coordination_tasks(branch),
        agents=build_development_agents(
            repo_root,
            patch_provider=patch_provider,
            test_provider=test_provider,
        ),
        checkpoint_dir=None,
        resume=False,
    )