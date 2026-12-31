"""Shared coordination state models."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from blender_agent.coordination.contracts import AgentExecutionResult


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
    plan_fingerprint: list[dict[str, Any]] | None = None