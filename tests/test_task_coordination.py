"""Dependency-ordered coordination through TaskAgent and validate_task_graph."""
import asyncio

import pytest

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.coordination.coordinator import run_coordinated_tasks
from blender_agent.planning.task_graph import TaskSpec
from tests.test_agent_contracts import ComponentLabelAgent, VerificationTallyAgent


class RecordingAgent:
    def __init__(self, *, agent_id="recorder", fail_on: str | None = None):
        self.agent_id = agent_id
        self.fail_on = fail_on
        self.call_order: list[str] = []

    def supports(self, task: TaskSpec) -> bool:
        return True

    async def execute(self, task: TaskSpec, context: AgentExecutionContext):
        self.call_order.append(task.task_id)
        if task.task_id == self.fail_on:
            return AgentExecutionResult(
                task_id=task.task_id,
                status="failed",
                agent_id=self.agent_id,
                reason="injected_failure",
            )
        return AgentExecutionResult(
            task_id=task.task_id,
            status="success",
            agent_id=self.agent_id,
            outputs={"run_id": context.run_id},
        )


def three_task_chain():
    return [
        TaskSpec("a", "component", "first", (), component="tyre", specification={}),
        TaskSpec("b", "component", "second", ("a",), component="rim", specification={}),
        TaskSpec("c", "verification", "third", ("b",), component="assembly", specification={}),
    ]


def test_runs_tasks_in_dependency_order():
    recorder = RecordingAgent()
    report = asyncio.run(run_coordinated_tasks(
        run_id="order",
        tasks=list(reversed(three_task_chain())),
        agents=[recorder],
    ))
    assert report.status == "success"
    assert report.execution_order == ["a", "b", "c"]
    assert recorder.call_order == ["a", "b", "c"]
    assert all(report.outcomes[key].status == "success" for key in ("a", "b", "c"))


def test_skips_dependants_when_prerequisite_fails():
    recorder = RecordingAgent(fail_on="b")
    report = asyncio.run(run_coordinated_tasks(
        run_id="blocked",
        tasks=three_task_chain(),
        agents=[recorder],
    ))
    assert report.status == "failed"
    assert report.outcomes["a"].status == "success"
    assert report.outcomes["b"].status == "failed"
    assert report.outcomes["c"].status == "skipped"
    assert report.outcomes["c"].reason == "prerequisite_failed"
    assert report.outcomes["c"].blocked_by == ("b",)
    assert recorder.call_order == ["a", "b"]


def test_heterogeneous_agents_share_coordinator():
    agents = [ComponentLabelAgent(), VerificationTallyAgent()]
    tasks = [
        TaskSpec(
            "tyre", "component", "Tyre.", (), component="tyre",
            specification={"outside_diameter_m": 0.6},
        ),
        TaskSpec(
            "assembly_fit", "verification", "Fit.", ("tyre",), component="assembly",
            specification={"checks": ("radial_fit",)},
        ),
    ]
    report = asyncio.run(run_coordinated_tasks(run_id="mixed", tasks=tasks, agents=agents))
    assert report.status == "success"
    assert report.outcomes["tyre"].result.agent_id == "component-label"
    assert report.outcomes["assembly_fit"].result.agent_id == "verification-tally"
    assert report.outcomes["assembly_fit"].result.outputs["dependencies_ready"] == 1