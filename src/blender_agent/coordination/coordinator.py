"""Dependency-ordered execution of TaskSpec work through TaskAgent implementations."""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Sequence

MAX_CORRECTIONS = 2

from blender_agent.coordination.verification import (
    TaskResultVerifier,
    VerificationContractError,
    normalize_verdict,
)
from blender_agent.coordination.contracts import (
    AgentContractError,
    AgentExecutionContext,
    AgentExecutionResult,
    TaskAgent,
    invoke_task_agent,
    isolate_execution_result,
)
from blender_agent.planning.task_graph import TaskSpec, validate_task_graph


@dataclass(frozen=True)
class CoordinatedTaskAttempt:
    index: int
    coordinated_status: str
    reason: str | None = None
    agent_result: AgentExecutionResult | None = None
    verification_feedback: dict[str, Any] | None = None


@dataclass(frozen=True)
class CoordinatedTaskOutcome:
    task_id: str
    status: str
    reason: str | None = None
    blocked_by: tuple[str, ...] = ()
    result: AgentExecutionResult | None = None
    attempts: tuple[CoordinatedTaskAttempt, ...] = ()
    escalation_required: bool = False


@dataclass
class CoordinationRunReport:
    run_id: str
    status: str
    execution_order: list[str] = field(default_factory=list)
    outcomes: dict[str, CoordinatedTaskOutcome] = field(default_factory=dict)


def dependency_context(
    run_id: str,
    task: TaskSpec,
    completed: dict[str, AgentExecutionResult],
) -> AgentExecutionContext:
    """Expose only declared upstream results, each as an isolated snapshot."""
    isolated = {
        dep: isolate_execution_result(completed[dep])
        for dep in task.dependencies
        if dep in completed
    }
    return AgentExecutionContext(run_id=run_id, completed=isolated)


def agent_context(
    run_id: str,
    task: TaskSpec,
    completed: dict[str, AgentExecutionResult],
    verification_feedback: dict[str, Any] | None,
) -> AgentExecutionContext:
    base = dependency_context(run_id, task, completed)
    if verification_feedback is None:
        return base
    return AgentExecutionContext(
        run_id=base.run_id,
        completed=base.completed,
        verification_feedback=copy.deepcopy(verification_feedback),
    )


def select_task_agent(agents: Sequence[TaskAgent], task: TaskSpec) -> TaskAgent:
    for agent in agents:
        if agent.supports(task):
            return agent
    raise AgentContractError(f"no_agent_for_task:{task.task_id}")


async def apply_verification(
    task: TaskSpec,
    result: AgentExecutionResult,
    *,
    run_id: str,
    completed: dict[str, AgentExecutionResult],
    verifier: TaskResultVerifier,
) -> tuple[str, str | None, bool]:
    """Return coordinated status, reason, and whether the verifier rejected a valid result."""
    isolated_result = isolate_execution_result(result)
    verify_context = dependency_context(run_id, task, completed)
    try:
        raw = await verifier.verify(task, isolated_result, verify_context)
        verdict = normalize_verdict(raw)
    except VerificationContractError as error:
        return "failed", str(error), False
    except Exception as error:
        return "failed", error.__class__.__name__, False
    if not verdict.accepted:
        return "failed", verdict.reason or "verification_rejected", True
    return "success", result.reason, False


async def _run_task_attempts(
    task: TaskSpec,
    *,
    run_id: str,
    completed: dict[str, AgentExecutionResult],
    agent: TaskAgent,
    verifier: TaskResultVerifier | None,
) -> CoordinatedTaskOutcome:
    attempts: list[CoordinatedTaskAttempt] = []
    verification_feedback: dict[str, Any] | None = None

    for attempt_index in range(MAX_CORRECTIONS + 1):
        try:
            context = agent_context(run_id, task, completed, verification_feedback)
            result = await invoke_task_agent(agent, task, context)
        except AgentContractError as error:
            attempts.append(CoordinatedTaskAttempt(
                attempt_index, "failed", str(error), None, verification_feedback,
            ))
            return CoordinatedTaskOutcome(
                task_id=task.task_id,
                status="failed",
                reason=str(error),
                attempts=tuple(attempts),
            )
        except Exception as error:
            attempts.append(CoordinatedTaskAttempt(
                attempt_index, "failed", error.__class__.__name__, None, verification_feedback,
            ))
            return CoordinatedTaskOutcome(
                task_id=task.task_id,
                status="failed",
                reason=error.__class__.__name__,
                attempts=tuple(attempts),
            )

        stored = isolate_execution_result(result)
        coordinated_status = stored.status
        coordinated_reason = stored.reason
        verifier_rejection = False
        if stored.status == "success" and verifier is not None:
            coordinated_status, coordinated_reason, verifier_rejection = await apply_verification(
                task, stored, run_id=run_id, completed=completed, verifier=verifier,
            )

        attempts.append(CoordinatedTaskAttempt(
            attempt_index,
            coordinated_status,
            coordinated_reason,
            stored,
            verification_feedback,
        ))

        if coordinated_status == "success":
            return CoordinatedTaskOutcome(
                task_id=task.task_id,
                status="success",
                reason=coordinated_reason,
                result=stored,
                attempts=tuple(attempts),
            )

        if stored.status != "success" or not verifier_rejection:
            return CoordinatedTaskOutcome(
                task_id=task.task_id,
                status=coordinated_status,
                reason=coordinated_reason,
                result=stored,
                attempts=tuple(attempts),
            )

        if not task.retry_safe:
            return CoordinatedTaskOutcome(
                task_id=task.task_id,
                status="failed",
                reason=coordinated_reason,
                result=stored,
                attempts=tuple(attempts),
            )

        if attempt_index >= MAX_CORRECTIONS:
            return CoordinatedTaskOutcome(
                task_id=task.task_id,
                status="failed",
                reason="escalation_required",
                result=stored,
                attempts=tuple(attempts),
                escalation_required=True,
            )

        verification_feedback = {
            "task_id": task.task_id,
            "attempt": attempt_index,
            "reason": coordinated_reason,
        }

    raise RuntimeError("correction_loop_exhausted")


def finalize_run_status(report: CoordinationRunReport):
    """Required tasks must all succeed; any failure or skip fails the run."""
    if any(outcome.status != "success" for outcome in report.outcomes.values()):
        report.status = "failed"
    else:
        report.status = "success"


async def run_coordinated_tasks(
    *,
    run_id: str,
    tasks: list[TaskSpec],
    agents: Sequence[TaskAgent],
    verifier: TaskResultVerifier | None = None,
) -> CoordinationRunReport:
    """Execute tasks in graph order, recording outcomes and skipping blocked dependants."""
    ordered = validate_task_graph(tasks)
    report = CoordinationRunReport(
        run_id=run_id,
        status="success",
        execution_order=[task.task_id for task in ordered],
    )
    completed: dict[str, AgentExecutionResult] = {}

    for task in ordered:
        blocked = tuple(
            dep for dep in task.dependencies
            if report.outcomes.get(dep) is None
            or report.outcomes[dep].status != "success"
        )
        if blocked:
            report.outcomes[task.task_id] = CoordinatedTaskOutcome(
                task_id=task.task_id,
                status="skipped",
                reason="prerequisite_failed",
                blocked_by=blocked,
            )
            continue

        try:
            agent = select_task_agent(agents, task)
        except AgentContractError as error:
            report.outcomes[task.task_id] = CoordinatedTaskOutcome(
                task_id=task.task_id,
                status="failed",
                reason=str(error),
            )
            continue

        outcome = await _run_task_attempts(
            task, run_id=run_id, completed=completed, agent=agent, verifier=verifier,
        )
        report.outcomes[task.task_id] = outcome
        if outcome.status == "success" and outcome.result is not None:
            completed[task.task_id] = outcome.result

    finalize_run_status(report)
    return report