"""Bounded verifier-driven corrections for retry-safe tasks only."""
import asyncio

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.coordination.coordinator import MAX_CORRECTIONS, run_coordinated_tasks
from blender_agent.coordination.verification import VerificationVerdict
from blender_agent.planning.task_graph import TaskSpec
from tests.test_task_coordination import RecordingAgent, three_task_chain


class CorrectingAgent:
    agent_id = "correcting"

    def __init__(self):
        self.attempts: list[dict | None] = []

    def supports(self, task: TaskSpec) -> bool:
        return True

    async def execute(self, task: TaskSpec, context: AgentExecutionContext):
        self.attempts.append(context.verification_feedback)
        fixed = context.verification_feedback is not None
        return AgentExecutionResult(
            task_id=task.task_id,
            status="success",
            agent_id=self.agent_id,
            outputs={"fixed": fixed},
        )


class RejectUnlessFixedVerifier:
    async def verify(self, task: TaskSpec, result: AgentExecutionResult, context: AgentExecutionContext):
        if task.task_id != "b":
            return VerificationVerdict(accepted=True)
        if result.outputs.get("fixed"):
            return VerificationVerdict(accepted=True)
        return VerificationVerdict(accepted=False, reason="needs_correction")


class AlwaysRejectVerifier:
    async def verify(self, task: TaskSpec, result: AgentExecutionResult, context: AgentExecutionContext):
        if task.task_id != "b":
            return VerificationVerdict(accepted=True)
        return VerificationVerdict(accepted=False, reason="still_wrong")


def retry_safe_chain():
    return [
        TaskSpec("a", "component", "A", (), component="tyre", specification={}, retry_safe=False),
        TaskSpec("b", "component", "B", ("a",), component="rim", specification={}, retry_safe=True),
        TaskSpec("c", "component", "C", ("b",), component="hub", specification={}, retry_safe=False),
    ]


def test_successful_correction_after_verifier_rejection():
    agent = CorrectingAgent()
    report = asyncio.run(run_coordinated_tasks(
        run_id="corrected",
        tasks=retry_safe_chain(),
        agents=[agent],
        verifier=RejectUnlessFixedVerifier(),
    ))
    assert report.status == "success"
    outcome = report.outcomes["b"]
    assert len(outcome.attempts) == 2
    assert outcome.attempts[0].coordinated_status == "failed"
    assert outcome.attempts[1].coordinated_status == "success"
    assert outcome.attempts[1].verification_feedback is not None
    assert outcome.attempts[1].verification_feedback["reason"] == "needs_correction"


def test_correction_exhaustion_records_escalation():
    report = asyncio.run(run_coordinated_tasks(
        run_id="exhausted",
        tasks=retry_safe_chain(),
        agents=[CorrectingAgent()],
        verifier=AlwaysRejectVerifier(),
    ))
    assert report.status == "failed"
    outcome = report.outcomes["b"]
    assert outcome.escalation_required is True
    assert outcome.reason == "escalation_required"
    assert len(outcome.attempts) == MAX_CORRECTIONS + 1
    assert report.outcomes["c"].status == "skipped"


def test_unsafe_task_is_never_retried_after_verifier_rejection():
    tasks = [
        TaskSpec("b", "component", "B", (), component="rim", specification={}, retry_safe=False),
    ]
    agent = CorrectingAgent()
    report = asyncio.run(run_coordinated_tasks(
        run_id="unsafe",
        tasks=tasks,
        agents=[agent],
        verifier=RejectUnlessFixedVerifier(),
    ))
    assert report.status == "failed"
    assert len(report.outcomes["b"].attempts) == 1
    assert report.outcomes["b"].escalation_required is False
    assert len(agent.attempts) == 1