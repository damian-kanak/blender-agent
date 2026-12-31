"""Safe restart recovery from execution checkpoints."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from blender_agent.coordination.checkpoints import load_checkpoint, normalize_json_compatible
from blender_agent.coordination.contracts import AgentExecutionResult
from blender_agent.coordination.models import CoordinatedTaskAttempt, CoordinatedTaskOutcome
from blender_agent.planning.task_graph import TaskSpec, validate_task_graph

KNOWN_CHECKPOINT_EVENT_KINDS = frozenset({
    "before_attempt",
    "after_attempt",
    "run_started",
    "task_skipped",
    "task_failed",
    "task_complete",
    "run_complete",
})
INTERRUPTED_EVENT_KINDS = frozenset({"before_attempt", "after_attempt", "run_started"})


class CheckpointRecoveryError(ValueError):
    pass


def build_plan_fingerprint(tasks: list[TaskSpec]) -> list[dict[str, Any]]:
    ordered = validate_task_graph(tasks)
    return normalize_json_compatible([_task_plan_entry(task) for task in ordered])


def _task_plan_entry(task: TaskSpec) -> dict[str, Any]:
    return {
        "task_id": task.task_id,
        "kind": task.kind,
        "instruction": task.instruction,
        "dependencies": list(task.dependencies),
        "component": task.component,
        "retry_safe": task.retry_safe,
        "specification": task.specification,
        "verification_criteria": list(task.verification_criteria),
    }


def _result_from_payload(payload: dict[str, Any] | None) -> AgentExecutionResult | None:
    if payload is None:
        return None
    return AgentExecutionResult(
        task_id=payload["task_id"],
        status=payload["status"],
        agent_id=payload["agent_id"],
        reason=payload.get("reason"),
        outputs=dict(payload.get("outputs") or {}),
    )


def _attempt_from_payload(payload: dict[str, Any]) -> CoordinatedTaskAttempt:
    return CoordinatedTaskAttempt(
        index=payload["index"],
        coordinated_status=payload["coordinated_status"],
        reason=payload.get("reason"),
        agent_result=_result_from_payload(payload.get("agent_result")),
        verification_feedback=payload.get("verification_feedback"),
    )


def _outcome_from_payload(payload: dict[str, Any]) -> CoordinatedTaskOutcome:
    return CoordinatedTaskOutcome(
        task_id=payload["task_id"],
        status=payload["status"],
        reason=payload.get("reason"),
        blocked_by=tuple(payload.get("blocked_by") or ()),
        result=_result_from_payload(payload.get("result")),
        attempts=tuple(_attempt_from_payload(row) for row in payload.get("attempts") or []),
        escalation_required=bool(payload.get("escalation_required")),
    )


def validate_checkpoint_for_resume(saved: dict[str, Any], *, tasks: list[TaskSpec], run_id: str):
    if saved.get("run_id") != run_id:
        raise CheckpointRecoveryError("run_id_mismatch")
    expected_plan = build_plan_fingerprint(tasks)
    saved_plan = normalize_json_compatible(saved.get("plan"))
    if saved_plan != expected_plan:
        raise CheckpointRecoveryError("plan_mismatch")
    event_kind = (saved.get("event") or {}).get("kind")
    if event_kind not in KNOWN_CHECKPOINT_EVENT_KINDS:
        raise CheckpointRecoveryError("unknown_checkpoint_event")
    if event_kind == "run_complete":
        raise CheckpointRecoveryError("run_already_complete")
    if event_kind in INTERRUPTED_EVENT_KINDS:
        raise CheckpointRecoveryError("interrupted_attempt")
    for task_id, row in (saved.get("outcomes") or {}).items():
        if row.get("status") == "in_progress":
            raise CheckpointRecoveryError(f"interrupted_task:{task_id}")


def restore_checkpoint_state(
    saved: dict[str, Any],
) -> tuple[dict[str, CoordinatedTaskOutcome], dict[str, AgentExecutionResult]]:
    outcomes: dict[str, CoordinatedTaskOutcome] = {}
    completed: dict[str, AgentExecutionResult] = {}
    for task_id, row in (saved.get("outcomes") or {}).items():
        status = row.get("status")
        if status == "in_progress":
            continue
        outcome = _outcome_from_payload(row)
        outcomes[task_id] = outcome
        if status == "success" and outcome.result is not None:
            completed[task_id] = outcome.result
    return outcomes, completed


def prepare_resume(
    checkpoint_path: Path,
    *,
    tasks: list[TaskSpec],
    run_id: str,
) -> tuple[dict[str, CoordinatedTaskOutcome], dict[str, AgentExecutionResult]]:
    if not checkpoint_path.is_file():
        raise CheckpointRecoveryError("checkpoint_missing")
    saved = load_checkpoint(checkpoint_path)
    validate_checkpoint_for_resume(saved, tasks=tasks, run_id=run_id)
    return restore_checkpoint_state(saved)