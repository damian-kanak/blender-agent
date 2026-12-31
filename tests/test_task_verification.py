"""Independent verifiers gate acceptance of otherwise successful agent results."""
import asyncio

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.coordination.coordinator import run_coordinated_tasks
from blender_agent.coordination.verification import VerificationVerdict
from blender_agent.planning.task_graph import TaskSpec
from tests.test_task_coordination import RecordingAgent, three_task_chain


class GateVerifier:
    def __init__(self, *, reject_on: str | None = None, raise_on: str | None = None):
        self.reject_on = reject_on
        self.raise_on = raise_on
        self.verified: list[str] = []

    async def verify(self, task: TaskSpec, result: AgentExecutionResult, context: AgentExecutionContext):
        self.verified.append(task.task_id)
        if self.raise_on and task.task_id == self.raise_on:
            raise RuntimeError("verifier_fault")
        if self.reject_on and task.task_id == self.reject_on:
            return VerificationVerdict(accepted=False, reason="independent_reject")
        return VerificationVerdict(accepted=True)


def test_verifier_accepts_valid_agent_results():
    verifier = GateVerifier()
    report = asyncio.run(run_coordinated_tasks(
        run_id="accepted",
        tasks=three_task_chain(),
        agents=[RecordingAgent()],
        verifier=verifier,
    ))
    assert report.status == "success"
    assert verifier.verified == ["a", "b", "c"]
    assert all(report.outcomes[key].status == "success" for key in ("a", "b", "c"))


def test_rejected_verification_fails_task_and_blocks_dependants():
    verifier = GateVerifier(reject_on="b")
    report = asyncio.run(run_coordinated_tasks(
        run_id="rejected",
        tasks=three_task_chain(),
        agents=[RecordingAgent()],
        verifier=verifier,
    ))
    assert report.status == "failed"
    assert report.outcomes["b"].status == "failed"
    assert report.outcomes["b"].reason == "independent_reject"
    assert report.outcomes["b"].result.status == "success"
    assert report.outcomes["c"].status == "skipped"
    assert report.outcomes["c"].blocked_by == ("b",)


def test_verifier_exception_fails_task_safely():
    verifier = GateVerifier(raise_on="b")
    recorder = RecordingAgent()
    report = asyncio.run(run_coordinated_tasks(
        run_id="verifier-error",
        tasks=three_task_chain(),
        agents=[recorder],
        verifier=verifier,
    ))
    assert report.status == "failed"
    assert report.outcomes["b"].status == "failed"
    assert report.outcomes["b"].reason == "RuntimeError"
    assert report.outcomes["c"].status == "skipped"
    assert recorder.call_order == ["a", "b"]