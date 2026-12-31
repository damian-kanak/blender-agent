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


def select_task_agent(agents: Sequence[TaskAgent], task: TaskSpec) -> TaskAgent:
    for agent in agents:
        if agent.supports(task):
            return agent
    raise AgentContractError(f"no_agent_for_task:{task.task_id}")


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

        agent = select_task_agent(agents, task)
        context = AgentExecutionContext(run_id=run_id, completed=dict(completed))
        result = await invoke_task_agent(agent, task, context)
        status = result.status
        report.outcomes[task.task_id] = CoordinatedTaskOutcome(
            task_id=task.task_id,
            status=status,
            reason=result.reason,
            result=result,
        )
        if status == "success":
            completed[task.task_id] = result
        elif status == "failed":
            report.status = "failed"

    return report