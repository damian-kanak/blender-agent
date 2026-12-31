"""Mandatory stages and dependency order for the standard development workflow."""
from __future__ import annotations

from blender_agent.development.providers import STANDARD_DEV_PLAN_ID
from blender_agent.development.specifications import DevelopmentError
from blender_agent.planning.task_graph import TaskSpec

MANDATORY_STAGE_IDS = (
    "branch_setup",
    "scope_plan",
    "implement_change",
    "run_tests",
    "record_acceptance",
    "orchestrator_finish",
    "pr_handoff",
)

REQUIRED_DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "branch_setup": (),
    "scope_plan": ("branch_setup",),
    "implement_change": ("scope_plan",),
    "run_tests": ("implement_change",),
    "record_acceptance": ("run_tests",),
    "orchestrator_finish": ("record_acceptance",),
    "pr_handoff": ("orchestrator_finish",),
}

STAGE_KIND_COMPONENT: dict[str, tuple[str, str]] = {
    "branch_setup": ("setup", "branch"),
    "scope_plan": ("plan", "scope"),
    "implement_change": ("implement", "code"),
    "run_tests": ("verify", "tests"),
    "record_acceptance": ("verify", "acceptance"),
    "orchestrator_finish": ("orchestrate", "finish"),
    "pr_handoff": ("handoff", "pr"),
}


def uses_standard_development_workflow(tasks: list[TaskSpec]) -> bool:
    for task in tasks:
        if task.task_id == "scope_plan" and task.component == "scope":
            return task.specification.get("plan_id") == STANDARD_DEV_PLAN_ID
    return False


def validate_mandatory_workflow_stages(tasks: list[TaskSpec]):
    """Require every mandatory stage with exact dependency ordering (no bypass)."""
    by_id = {task.task_id: task for task in tasks}
    ids = set(by_id)
    mandatory = set(MANDATORY_STAGE_IDS)
    if ids != mandatory:
        missing = mandatory - ids
        if missing:
            raise DevelopmentError(f"missing_mandatory_stage:{sorted(missing)[0]}")
        extra = ids - mandatory
        raise DevelopmentError(f"unexpected_workflow_stage:{sorted(extra)[0]}")
    for stage_id in MANDATORY_STAGE_IDS:
        task = by_id[stage_id]
        if task.dependencies != REQUIRED_DEPENDENCIES[stage_id]:
            raise DevelopmentError(f"workflow_dependency_violation:{stage_id}")
        expected_kind, expected_component = STAGE_KIND_COMPONENT[stage_id]
        if task.kind != expected_kind or task.component != expected_component:
            raise DevelopmentError(f"workflow_stage_mismatch:{stage_id}")