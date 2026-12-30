import pytest

from blender_agent.planning.specifications import validate_planned_specifications
from blender_agent.planning.providers import motorcycle_front_wheel_plan
from blender_agent.planning.task_graph import PlanningError, TaskSpec


def test_motorcycle_plan_specs_are_supported():
    validate_planned_specifications(motorcycle_front_wheel_plan("wheel"))


def test_rejects_unknown_specification_field():
    tasks = motorcycle_front_wheel_plan("wheel")
    bad = list(tasks)
    tyre = bad[0]
    bad[0] = TaskSpec(
        task_id=tyre.task_id,
        kind=tyre.kind,
        component=tyre.component,
        instruction=tyre.instruction,
        dependencies=tyre.dependencies,
        specification={**tyre.specification, "spoke_count": 5},
        verification_criteria=tyre.verification_criteria,
    )
    with pytest.raises(PlanningError, match="unsupported_specification:tyre"):
        validate_planned_specifications(bad)