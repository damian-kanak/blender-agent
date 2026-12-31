"""Two mock agents must conform to the same TaskSpec execution contract."""
import asyncio

import pytest

from blender_agent.coordination.contracts import (
    AgentContractError,
    AgentExecutionContext,
    AgentExecutionResult,
    TaskAgent,
    invoke_task_agent,
)
from blender_agent.planning.task_graph import TaskSpec


def tyre_task() -> TaskSpec:
    return TaskSpec(
        task_id="tyre",
        kind="component",
        component="tyre",
        instruction="Add one tyre mesh.",
        dependencies=(),
        specification={"outside_diameter_m": 0.6},
        verification_criteria=("geometry_spec_matches",),
    )


class ComponentLabelAgent:
    agent_id = "component-label"

    def supports(self, task: TaskSpec) -> bool:
        return task.kind == "component" and task.component is not None

    async def execute(self, task: TaskSpec, context: AgentExecutionContext):
        return AgentExecutionResult(
            task_id=task.task_id,
            status="success",
            agent_id=self.agent_id,
            reason="labelled",
            outputs={"label": task.component, "run_id": context.run_id},
        )


class VerificationTallyAgent:
    agent_id = "verification-tally"

    def supports(self, task: TaskSpec) -> bool:
        return task.kind == "verification"

    async def execute(self, task: TaskSpec, context: AgentExecutionContext):
        upstream = len(task.dependencies)
        ready = sum(1 for dep in task.dependencies if dep in context.completed)
        return AgentExecutionResult(
            task_id=task.task_id,
            status="success" if ready == upstream else "skipped",
            agent_id=self.agent_id,
            outputs={"dependencies_ready": ready, "dependencies_total": upstream},
        )


@pytest.mark.parametrize("agent", [ComponentLabelAgent(), VerificationTallyAgent()])
def test_mock_agents_implement_task_agent_protocol(agent):
    assert isinstance(agent, TaskAgent)


def test_two_agents_execute_through_shared_invoke():
    context = AgentExecutionContext(run_id="run-19b")
    tyre = tyre_task()
    label = asyncio.run(invoke_task_agent(ComponentLabelAgent(), tyre, context))
    assert label.status == "success"
    assert label.outputs["label"] == "tyre"

    verify = TaskSpec(
        task_id="assembly_fit",
        kind="verification",
        component="assembly",
        instruction="Verify fit.",
        dependencies=("tyre",),
        specification={"checks": ("radial_fit",)},
        verification_criteria=("assembly_passed",),
    )
    context_with_tyre = AgentExecutionContext(run_id="run-19b", completed={"tyre": label})
    tally_skipped = asyncio.run(
        invoke_task_agent(VerificationTallyAgent(), verify, context_with_tyre),
    )
    assert tally_skipped.status == "success"
    assert tally_skipped.outputs["dependencies_ready"] == 1


def test_invoke_rejects_unsupported_task():
    verify = TaskSpec(
        task_id="assembly_fit",
        kind="verification",
        component="assembly",
        instruction="Verify fit.",
        dependencies=(),
        specification={},
        verification_criteria=(),
    )
    with pytest.raises(AgentContractError, match="unsupported_task"):
        asyncio.run(invoke_task_agent(ComponentLabelAgent(), verify, AgentExecutionContext("r")))


def test_invoke_rejects_task_id_mismatch():
    class MismatchAgent:
        agent_id = "mismatch"

        def supports(self, task: TaskSpec) -> bool:
            return True

        async def execute(self, task: TaskSpec, context: AgentExecutionContext):
            return AgentExecutionResult(
                task_id="other",
                status="success",
                agent_id=self.agent_id,
            )

    with pytest.raises(AgentContractError, match="task_id_mismatch"):
        asyncio.run(invoke_task_agent(MismatchAgent(), tyre_task(), AgentExecutionContext("r")))