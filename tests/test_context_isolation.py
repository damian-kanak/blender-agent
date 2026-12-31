"""Selective dependency context and mutation isolation in coordinated runs."""
import asyncio

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.coordination.coordinator import run_coordinated_tasks
from blender_agent.planning.task_graph import TaskSpec


class ContextKeySpy:
    agent_id = "context-spy"

    def __init__(self):
        self.completed_keys: list[tuple[str, ...]] = []

    def supports(self, task: TaskSpec) -> bool:
        return True

    async def execute(self, task: TaskSpec, context: AgentExecutionContext):
        self.completed_keys.append(tuple(sorted(context.completed)))
        return AgentExecutionResult(
            task_id=task.task_id,
            status="success",
            agent_id=self.agent_id,
            outputs={"task": task.task_id},
        )


class OutputMutator:
    agent_id = "output-mutator"

    def supports(self, task: TaskSpec) -> bool:
        return True

    async def execute(self, task: TaskSpec, context: AgentExecutionContext):
        for upstream in context.completed.values():
            upstream.outputs["mutated"] = True
            nested = upstream.outputs.get("nested")
            if isinstance(nested, dict):
                nested["value"] = "changed"
        return AgentExecutionResult(
            task_id=task.task_id,
            status="success",
            agent_id=self.agent_id,
            outputs={"nested": {"value": task.task_id}},
        )


def linear_graph():
    return [
        TaskSpec(
            "a", "component", "A", (),
            component="tyre",
            specification={},
            verification_criteria=(),
        ),
        TaskSpec(
            "b", "component", "B", ("a",),
            component="rim",
            specification={},
            verification_criteria=(),
        ),
        TaskSpec(
            "c", "component", "C", ("b",),
            component="hub",
            specification={},
            verification_criteria=(),
        ),
    ]


def test_agent_receives_only_declared_dependency_results():
    spy = ContextKeySpy()
    report = asyncio.run(run_coordinated_tasks(
        run_id="selective",
        tasks=linear_graph(),
        agents=[spy],
    ))
    assert report.status == "success"
    assert spy.completed_keys[0] == ()
    assert spy.completed_keys[1] == ("a",)
    assert spy.completed_keys[2] == ("b",)


def test_mutating_dependency_views_does_not_alter_stored_results():
    mutator = OutputMutator()
    report = asyncio.run(run_coordinated_tasks(
        run_id="isolated",
        tasks=linear_graph(),
        agents=[mutator],
    ))
    assert report.status == "success"
    assert report.outcomes["a"].result.outputs == {"nested": {"value": "a"}}
    assert "mutated" not in report.outcomes["a"].result.outputs
    assert report.outcomes["b"].result.outputs["nested"]["value"] == "b"
    assert report.outcomes["c"].result.outputs["nested"]["value"] == "c"