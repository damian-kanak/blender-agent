"""Task graph validation and execution order."""
from dataclasses import dataclass, field
from typing import Any


class PlanningError(ValueError):
    pass


@dataclass(frozen=True)
class TaskSpec:
    task_id: str
    kind: str
    instruction: str
    dependencies: tuple[str, ...] = ()
    component: str | None = None
    specification: dict[str, Any] = field(default_factory=dict)
    verification_criteria: tuple[str, ...] = ()
    retry_safe: bool = False


def validate_task_graph(tasks: list[TaskSpec]) -> list[TaskSpec]:
    """Return tasks in dependency order or raise on missing or circular references."""
    if not tasks:
        raise PlanningError("plan_tasks_missing")
    ids = {task.task_id for task in tasks}
    if len(ids) != len(tasks):
        raise PlanningError("duplicate_task_id")
    for task in tasks:
        for dep in task.dependencies:
            if dep not in ids:
                raise PlanningError(f"missing_dependency:{task.task_id}:{dep}")
    incoming = {task.task_id: 0 for task in tasks}
    outgoing: dict[str, list[str]] = {task.task_id: [] for task in tasks}
    for task in tasks:
        for dep in task.dependencies:
            incoming[task.task_id] += 1
            outgoing[dep].append(task.task_id)
    order = []
    ready = [task_id for task_id, count in incoming.items() if count == 0]
    while ready:
        current = ready.pop(0)
        order.append(current)
        for child in outgoing[current]:
            incoming[child] -= 1
            if incoming[child] == 0:
                ready.append(child)
    if len(order) != len(tasks):
        raise PlanningError("circular_dependency")
    by_id = {task.task_id: task for task in tasks}
    return [by_id[task_id] for task_id in order]