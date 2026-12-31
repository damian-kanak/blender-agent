"""Validate complete development plans (graph + specifications)."""
from __future__ import annotations

from blender_agent.development.specifications import validate_development_specifications
from blender_agent.development.workflow import (
    uses_standard_development_workflow,
    validate_mandatory_workflow_stages,
)
from blender_agent.planning.task_graph import TaskSpec, validate_task_graph


def validate_development_plan(tasks: list[TaskSpec]) -> list[TaskSpec]:
    """Return dependency-ordered tasks after graph and specification validation."""
    if uses_standard_development_workflow(tasks):
        validate_mandatory_workflow_stages(tasks)
    ordered = validate_task_graph(tasks)
    validate_development_specifications(ordered)
    return ordered