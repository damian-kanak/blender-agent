"""Coordinator records failures and never succeeds when a required task did not."""
import asyncio

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.coordination.coordinator import finalize_run_status, run_coordinated_tasks
from blender_agent.planning.task_graph import TaskSpec
from tests.test_task_coordination import RecordingAgent, three_task_chain


class ExplodingAgent:
    agent_id = "exploding"

    def __init__(self, on: str):
        self.on = on
        self.call_order: list[str] = []

    def supports(self, task: TaskSpec) -> bool:
        return True

    async def execute(self, task: TaskSpec, context: AgentExecutionContext):
        self.call_order.append(task.task_id)
        if task.task_id == self.on:
            raise RuntimeError("simulated_agent_fault")
        return AgentExecutionResult(
            task_id=task.task_id,
            status="success",
            agent_id=self.agent_id,
        )


class TyreOnlyAgent:
    agent_id = "tyre-only"

    def supports(self, task: TaskSpec) -> bool:
        return task.task_id == "a"

    async def execute(self, task: TaskSpec, context: AgentExecutionContext):
        return AgentExecutionResult(
            task_id=task.task_id,
            status="success",
            agent_id=self.agent_id,
        )


def test_agent_exception_becomes_failed_outcome_and_blocks_dependants():
    agent = ExplodingAgent(on="b")
    report = asyncio.run(run_coordinated_tasks(
        run_id="exception",
        tasks=three_task_chain(),
        agents=[agent],
    ))
    assert report.status == "failed"
    assert report.outcomes["b"].status == "failed"
    assert report.outcomes["b"].reason == "RuntimeError"
    assert report.outcomes["b"].result is None
    assert report.outcomes["c"].status == "skipped"
    assert report.outcomes["c"].blocked_by == ("b",)
    assert agent.call_order == ["a", "b"]


def test_skipped_required_task_prevents_overall_success():
    recorder = RecordingAgent(fail_on="b")
    report = asyncio.run(run_coordinated_tasks(
        run_id="skipped-not-success",
        tasks=three_task_chain(),
        agents=[recorder],
    ))
    assert report.outcomes["c"].status == "skipped"
    assert report.status == "failed"


def test_finalize_run_status_requires_all_successes():
    from blender_agent.coordination.coordinator import CoordinatedTaskOutcome, CoordinationRunReport

    report = CoordinationRunReport(run_id="x", status="success")
    report.outcomes["a"] = CoordinatedTaskOutcome("a", "success")
    report.outcomes["b"] = CoordinatedTaskOutcome("b", "skipped", reason="prerequisite_failed")
    finalize_run_status(report)
    assert report.status == "failed"


def test_missing_agent_records_failed_outcome():
    tasks = three_task_chain()
    report = asyncio.run(run_coordinated_tasks(
        run_id="no-agent",
        tasks=tasks,
        agents=[TyreOnlyAgent()],
    ))
    assert report.status == "failed"
    assert report.outcomes["a"].status == "success"
    assert report.outcomes["b"].status == "failed"
    assert "no_agent_for_task" in report.outcomes["b"].reason
    assert report.outcomes["c"].status == "skipped"