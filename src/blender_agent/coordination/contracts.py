"""Execution contracts for coordination agents working on TaskSpec work units."""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from blender_agent.planning.task_graph import TaskSpec


class AgentContractError(ValueError):
    pass


@dataclass(frozen=True)
class AgentExecutionContext:
    """Per-task view of upstream work; completed holds only declared dependency results."""

    run_id: str
    completed: dict[str, AgentExecutionResult] = field(default_factory=dict)
    verification_feedback: dict[str, Any] | None = None


def isolate_execution_result(result: AgentExecutionResult) -> AgentExecutionResult:
    """Return a detached snapshot so coordinator state cannot be mutated through outputs."""
    return AgentExecutionResult(
        task_id=result.task_id,
        status=result.status,
        agent_id=result.agent_id,
        reason=result.reason,
        outputs=copy.deepcopy(result.outputs),
    )


@dataclass(frozen=True)
class AgentExecutionResult:
    task_id: str
    status: str
    agent_id: str
    reason: str | None = None
    outputs: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if self.status not in ("success", "failed", "skipped"):
            raise AgentContractError(f"invalid_status:{self.status}")
        if not self.task_id.strip():
            raise AgentContractError("missing_task_id")
        if not self.agent_id.strip():
            raise AgentContractError("missing_agent_id")


@runtime_checkable
class TaskAgent(Protocol):
    """Shared execution surface for heterogeneous agents on planned tasks."""

    @property
    def agent_id(self) -> str:
        ...

    def supports(self, task: TaskSpec) -> bool:
        ...

    async def execute(
        self, task: TaskSpec, context: AgentExecutionContext,
    ) -> AgentExecutionResult:
        ...


def _validate_result(task: TaskSpec, agent_id: str, result: AgentExecutionResult):
    if result.task_id != task.task_id:
        raise AgentContractError("task_id_mismatch")
    if result.agent_id != agent_id:
        raise AgentContractError("agent_id_mismatch")


async def invoke_task_agent(
    agent: TaskAgent,
    task: TaskSpec,
    context: AgentExecutionContext,
) -> AgentExecutionResult:
    """Run an agent through the shared contract checks used by future coordinators."""
    if not isinstance(agent, TaskAgent):
        raise AgentContractError("agent_does_not_implement_task_agent")
    if not agent.supports(task):
        raise AgentContractError(f"unsupported_task:{task.task_id}:{agent.agent_id}")
    result = await agent.execute(task, context)
    if not isinstance(result, AgentExecutionResult):
        raise AgentContractError("invalid_result_type")
    _validate_result(task, agent.agent_id, result)
    return result