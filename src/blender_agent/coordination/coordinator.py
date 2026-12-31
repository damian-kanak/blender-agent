"""Dependency-ordered execution of TaskSpec work through TaskAgent implementations."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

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
class CoordinatedTaskOutcome:
    task_id: str
    status: str
    reason: str | None = None
    blocked_by: tuple[str, ...] = ()
    result: AgentExecutionResult | None = None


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


def select_task_agent(agents: Sequence[TaskAgent], task: TaskSpec) -> TaskAgent:
    for agent in agents:
        if agent.supports(task):
            return agent
    raise AgentContractError(f"no_agent_for_task:{task.task_id}")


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
            context = dependency_context(run_id, task, completed)
            result = await invoke_task_agent(agent, task, context)
        except AgentContractError as error:
            report.outcomes[task.task_id] = CoordinatedTaskOutcome(
                task_id=task.task_id,
                status="failed",
                reason=str(error),
            )
            continue
        except Exception as error:
            report.outcomes[task.task_id] = CoordinatedTaskOutcome(
                task_id=task.task_id,
                status="failed",
                reason=error.__class__.__name__,
            )
            continue

        stored = isolate_execution_result(result)
        report.outcomes[task.task_id] = CoordinatedTaskOutcome(
            task_id=task.task_id,
            status=stored.status,
            reason=stored.reason,
            result=stored,
        )
        if stored.status == "success":
            completed[task.task_id] = stored

    finalize_run_status(report)
    return report