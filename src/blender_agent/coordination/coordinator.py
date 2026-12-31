"""Dependency-ordered execution of TaskSpec work through TaskAgent implementations."""
from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path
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
from blender_agent.coordination.checkpoints import atomic_write_json, normalize_json_compatible
from blender_agent.coordination.models import (
    CoordinatedTaskAttempt,
    CoordinatedTaskOutcome,
    CoordinationRunReport,
)
from blender_agent.coordination.recovery import CheckpointRecoveryError, build_plan_fingerprint, prepare_resume


def _result_payload(result: AgentExecutionResult | None) -> dict[str, Any] | None:
    if result is None:
        return None
    return {
        "task_id": result.task_id,
        "status": result.status,
        "agent_id": result.agent_id,
        "reason": result.reason,
        "outputs": result.outputs,
    }


def _attempt_payload(attempt: CoordinatedTaskAttempt) -> dict[str, Any]:
    return {
        "index": attempt.index,
        "coordinated_status": attempt.coordinated_status,
        "reason": attempt.reason,
        "agent_result": _result_payload(attempt.agent_result),
        "verification_feedback": attempt.verification_feedback,
    }


def _outcome_payload(outcome: CoordinatedTaskOutcome) -> dict[str, Any]:
    return {
        "task_id": outcome.task_id,
        "status": outcome.status,
        "reason": outcome.reason,
        "blocked_by": list(outcome.blocked_by),
        "result": _result_payload(outcome.result),
        "attempts": [_attempt_payload(row) for row in outcome.attempts],
        "escalation_required": outcome.escalation_required,
    }


def _checkpoint_worktree_snapshot(
    provider: Callable[[], dict[str, Any]] | None,
) -> dict[str, Any] | None:
    if provider is None:
        return None
    return normalize_json_compatible(provider())


def write_execution_checkpoint(
    path: Path,
    report: CoordinationRunReport,
    *,
    event: str,
    completed: dict[str, AgentExecutionResult],
    task_id: str | None = None,
    attempt_index: int | None = None,
    in_progress_attempts: tuple[CoordinatedTaskAttempt, ...] = (),
    worktree: dict[str, Any] | None = None,
):
    outcomes = {key: _outcome_payload(value) for key, value in report.outcomes.items()}
    if task_id is not None and in_progress_attempts:
        existing = outcomes.get(task_id)
        if existing is None:
            outcomes[task_id] = _outcome_payload(CoordinatedTaskOutcome(
                task_id=task_id,
                status="in_progress",
                attempts=in_progress_attempts,
            ))
        else:
            existing = dict(existing)
            existing["attempts"] = [_attempt_payload(row) for row in in_progress_attempts]
            existing["status"] = "in_progress"
            outcomes[task_id] = existing
    payload: dict[str, Any] = {
        "run_id": report.run_id,
        "status": report.status,
        "execution_order": list(report.execution_order),
        "plan": normalize_json_compatible(report.plan_fingerprint),
        "outcomes": outcomes,
        "completed": {key: _result_payload(value) for key, value in completed.items()},
        "event": {"kind": event, "task_id": task_id, "attempt_index": attempt_index},
    }
    if worktree is not None:
        payload["worktree"] = worktree
    atomic_write_json(path, payload)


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
    report: CoordinationRunReport,
    checkpoint_path: Path | None = None,
    checkpoint_worktree_provider: Callable[[], dict[str, Any]] | None = None,
) -> CoordinatedTaskOutcome:
    attempts: list[CoordinatedTaskAttempt] = []
    verification_feedback: dict[str, Any] | None = None

    for attempt_index in range(MAX_CORRECTIONS + 1):
        if checkpoint_path is not None:
            write_execution_checkpoint(
                checkpoint_path, report,
                event="before_attempt",
                completed=completed,
                task_id=task.task_id,
                attempt_index=attempt_index,
                in_progress_attempts=tuple(attempts),
                worktree=_checkpoint_worktree_snapshot(checkpoint_worktree_provider),
            )
        try:
            context = agent_context(run_id, task, completed, verification_feedback)
            result = await invoke_task_agent(agent, task, context)
        except AgentContractError as error:
            attempts.append(CoordinatedTaskAttempt(
                attempt_index, "failed", str(error), None, verification_feedback,
            ))
            outcome = CoordinatedTaskOutcome(
                task_id=task.task_id,
                status="failed",
                reason=str(error),
                attempts=tuple(attempts),
            )
            if checkpoint_path is not None:
                write_execution_checkpoint(
                    checkpoint_path, report,
                    event="after_attempt",
                    completed=completed,
                    task_id=task.task_id,
                    attempt_index=attempt_index,
                    in_progress_attempts=tuple(attempts),
                    worktree=_checkpoint_worktree_snapshot(checkpoint_worktree_provider),
                )
            return outcome
        except Exception as error:
            attempts.append(CoordinatedTaskAttempt(
                attempt_index, "failed", error.__class__.__name__, None, verification_feedback,
            ))
            outcome = CoordinatedTaskOutcome(
                task_id=task.task_id,
                status="failed",
                reason=error.__class__.__name__,
                attempts=tuple(attempts),
            )
            if checkpoint_path is not None:
                write_execution_checkpoint(
                    checkpoint_path, report,
                    event="after_attempt",
                    completed=completed,
                    task_id=task.task_id,
                    attempt_index=attempt_index,
                    in_progress_attempts=tuple(attempts),
                    worktree=_checkpoint_worktree_snapshot(checkpoint_worktree_provider),
                )
            return outcome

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
        if checkpoint_path is not None:
            write_execution_checkpoint(
                checkpoint_path, report,
                event="after_attempt",
                completed=completed,
                task_id=task.task_id,
                attempt_index=attempt_index,
                in_progress_attempts=tuple(attempts),
                worktree=_checkpoint_worktree_snapshot(checkpoint_worktree_provider),
            )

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
    checkpoint_dir: Path | None = None,
    checkpoint_worktree_provider: Callable[[], dict[str, Any]] | None = None,
    resume: bool = False,
) -> CoordinationRunReport:
    """Execute tasks in graph order, recording outcomes and skipping blocked dependants."""
    ordered = validate_task_graph(tasks)
    plan_fingerprint = build_plan_fingerprint(tasks)
    report = CoordinationRunReport(
        run_id=run_id,
        status="success",
        execution_order=[task.task_id for task in ordered],
        plan_fingerprint=plan_fingerprint,
    )
    completed: dict[str, AgentExecutionResult] = {}
    checkpoint_path = None
    if checkpoint_dir is not None:
        checkpoint_dir.mkdir(parents=True, exist_ok=True)
        checkpoint_path = checkpoint_dir / "checkpoint.json"
        if checkpoint_path.is_file():
            if not resume:
                raise CheckpointRecoveryError("checkpoint_exists")
            restored_outcomes, completed = prepare_resume(
                checkpoint_path, tasks=tasks, run_id=run_id,
            )
            report.outcomes.update(restored_outcomes)
        elif resume:
            raise CheckpointRecoveryError("checkpoint_missing")
        else:
            write_execution_checkpoint(
                checkpoint_path,
                report,
                event="run_started",
                completed=completed,
                worktree=_checkpoint_worktree_snapshot(checkpoint_worktree_provider),
            )

    for task in ordered:
        if task.task_id in report.outcomes:
            continue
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
            if checkpoint_path is not None:
                write_execution_checkpoint(
                    checkpoint_path, report,
                    event="task_skipped",
                    completed=completed,
                    task_id=task.task_id,
                    worktree=_checkpoint_worktree_snapshot(checkpoint_worktree_provider),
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
            if checkpoint_path is not None:
                write_execution_checkpoint(
                    checkpoint_path, report,
                    event="task_failed",
                    completed=completed,
                    task_id=task.task_id,
                    worktree=_checkpoint_worktree_snapshot(checkpoint_worktree_provider),
                )
            continue

        outcome = await _run_task_attempts(
            task,
            run_id=run_id,
            completed=completed,
            agent=agent,
            verifier=verifier,
            report=report,
            checkpoint_path=checkpoint_path,
            checkpoint_worktree_provider=checkpoint_worktree_provider,
        )
        report.outcomes[task.task_id] = outcome
        if outcome.status == "success" and outcome.result is not None:
            completed[task.task_id] = outcome.result
        if checkpoint_path is not None:
            write_execution_checkpoint(
                checkpoint_path, report,
                event="task_complete",
                completed=completed,
                task_id=task.task_id,
                worktree=_checkpoint_worktree_snapshot(checkpoint_worktree_provider),
            )

    finalize_run_status(report)
    if checkpoint_path is not None:
        write_execution_checkpoint(
            checkpoint_path,
            report,
            event="run_complete",
            completed=completed,
            worktree=_checkpoint_worktree_snapshot(checkpoint_worktree_provider),
        )
    return report