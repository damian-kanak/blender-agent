"""Mandatory stages and dependency order for the standard development workflow."""
from __future__ import annotations

from blender_agent.development.providers import (
    COMMIT_FILES_BINDING,
    COMMIT_HEAD_BINDING,
    COMMIT_TASK_ID,
    IMPLEMENTER_TASK_ID,
    STANDARD_DEV_PLAN_ID,
)
from blender_agent.development.specifications import DevelopmentError
from blender_agent.planning.task_graph import TaskSpec

MANDATORY_STAGE_IDS = (
    "branch_setup",
    "scope_plan",
    IMPLEMENTER_TASK_ID,
    COMMIT_TASK_ID,
    "run_tests",
    "record_acceptance",
    "orchestrator_finish",
    "pr_handoff",
)

REQUIRED_DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "branch_setup": (),
    "scope_plan": ("branch_setup",),
    IMPLEMENTER_TASK_ID: ("scope_plan",),
    COMMIT_TASK_ID: (IMPLEMENTER_TASK_ID,),
    "run_tests": (COMMIT_TASK_ID,),
    "record_acceptance": ("run_tests",),
    "orchestrator_finish": ("record_acceptance",),
    "pr_handoff": ("orchestrator_finish",),
}

STAGE_KIND_COMPONENT: dict[str, tuple[str, str]] = {
    "branch_setup": ("setup", "branch"),
    "scope_plan": ("plan", "scope"),
    IMPLEMENTER_TASK_ID: ("implement", "code"),
    COMMIT_TASK_ID: ("commit", "git"),
    "run_tests": ("verify", "tests"),
    "record_acceptance": ("verify", "acceptance"),
    "orchestrator_finish": ("orchestrate", "finish"),
    "pr_handoff": ("handoff", "pr"),
}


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
    scope = by_id["scope_plan"]
    if scope.specification.get("plan_id") != STANDARD_DEV_PLAN_ID:
        raise DevelopmentError("workflow_plan_id_mismatch:scope_plan")
    for stage_id in MANDATORY_STAGE_IDS:
        task = by_id[stage_id]
        if task.dependencies != REQUIRED_DEPENDENCIES[stage_id]:
            raise DevelopmentError(f"workflow_dependency_violation:{stage_id}")
        expected_kind, expected_component = STAGE_KIND_COMPONENT[stage_id]
        if task.kind != expected_kind or task.component != expected_component:
            raise DevelopmentError(f"workflow_stage_mismatch:{stage_id}")
        if stage_id == COMMIT_TASK_ID:
            _validate_commit_stage_binding(task)


def _validate_commit_stage_binding(task: TaskSpec):
    spec = task.specification
    if spec.get("implementer_task_id") != IMPLEMENTER_TASK_ID:
        raise DevelopmentError("workflow_commit_binding_violation:implementer_task_id")
    if spec.get("expected_head") != COMMIT_HEAD_BINDING:
        raise DevelopmentError("workflow_commit_binding_violation:expected_head")
    if spec.get("expected_files") != [COMMIT_FILES_BINDING]:
        raise DevelopmentError("workflow_commit_binding_violation:expected_files")