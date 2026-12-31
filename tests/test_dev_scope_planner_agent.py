"""Scope planner TaskAgent (Experiment 19C stage C5.3)."""
import asyncio

import pytest

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult, invoke_task_agent
from blender_agent.development.agents.scope_planner import ScopePlannerAgent
from blender_agent.development.providers import STANDARD_DEV_PLAN_ID, workflow_task_from_plan, standard_development_workflow_plan
from blender_agent.development.specifications import DevelopmentError

BRANCH = "experiment-19c-development-coordination"


def scope_task():
    return workflow_task_from_plan(standard_development_workflow_plan(BRANCH), "scope_plan")


def branch_setup_result(*, branch: str = BRANCH, head: str = "head000", status: str = "success") -> AgentExecutionResult:
    return AgentExecutionResult(
        task_id="branch_setup",
        status=status,
        agent_id="dev-branch-setup",
        reason="branch_ready",
        outputs={
            "branch": branch,
            "head": head,
            "checklist_path": f"docs/acceptance/{branch}.json",
        },
    )


def test_scope_planner_validates_standard_plan_fingerprint():
    agent = ScopePlannerAgent()
    result = asyncio.run(invoke_task_agent(
        agent,
        scope_task(),
        AgentExecutionContext(
            "scope",
            completed={"branch_setup": branch_setup_result()},
        ),
    ))
    assert result.status == "success"
    assert result.outputs["plan_id"] == STANDARD_DEV_PLAN_ID
    assert result.outputs["branch"] == BRANCH
    assert "implement_change" in result.outputs["task_ids"]
    assert result.outputs["verification"]["plan_fingerprint"] is True
    assert isinstance(result.outputs["plan_fingerprint"], list)
    assert len(result.outputs["plan_fingerprint"]) >= 8


def test_scope_planner_requires_branch_setup_dependency():
    agent = ScopePlannerAgent()
    result = asyncio.run(invoke_task_agent(agent, scope_task(), AgentExecutionContext("scope")))
    assert result.status == "failed"
    assert result.reason == "branch_setup_required"


def test_scope_planner_rejects_failed_branch_setup():
    agent = ScopePlannerAgent()
    result = asyncio.run(invoke_task_agent(
        agent,
        scope_task(),
        AgentExecutionContext("scope", completed={"branch_setup": branch_setup_result(status="failed")}),
    ))
    assert result.status == "failed"
    assert result.reason == "branch_setup_not_verified"


def test_scope_planner_rejects_plan_over_task_limit():
    task = scope_task()
    from blender_agent.planning.task_graph import TaskSpec

    limited = TaskSpec(
        task_id=task.task_id,
        kind=task.kind,
        component=task.component,
        instruction=task.instruction,
        dependencies=task.dependencies,
        specification={**task.specification, "max_tasks": 1},
        verification_criteria=task.verification_criteria,
    )
    agent = ScopePlannerAgent()
    result = asyncio.run(invoke_task_agent(
        agent,
        limited,
        AgentExecutionContext("scope", completed={"branch_setup": branch_setup_result()}),
    ))
    assert result.status == "failed"
    assert result.reason == "plan_task_limit_exceeded"