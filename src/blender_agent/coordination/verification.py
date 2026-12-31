"""Independent verification of agent results before accepting coordinated outcomes."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.planning.task_graph import TaskSpec


@dataclass(frozen=True)
class VerificationVerdict:
    accepted: bool
    reason: str | None = None


@runtime_checkable
class TaskResultVerifier(Protocol):
    async def verify(
        self,
        task: TaskSpec,
        result: AgentExecutionResult,
        context: AgentExecutionContext,
    ) -> VerificationVerdict:
        ...