"""Validate planned task specifications and bind them to component scenes."""
from __future__ import annotations

from blender_agent.blender.experimental_tyre import Dimensions
from blender_agent.blender.front_wheel import BrakeDiscDimensions, HubDimensions
from blender_agent.blender.geometry import TyreSpec
from blender_agent.blender.wheel import RimDimensions
from blender_agent.planning.task_graph import PlanningError, TaskSpec

SPEC_SCHEMAS = {
    "tyre": frozenset({"outside_diameter_m", "width_m", "centre_m"}),
    "rim": frozenset({"outside_diameter_m", "bore_diameter_m", "width_m"}),
    "hub": frozenset({"outside_diameter_m", "width_m", "mounts_on"}),
    "brake_discs": frozenset({"count", "diameter_m", "thickness_m", "mounts_on"}),
    "assembly": frozenset({"checks"}),
}

MOUNTS_ON = {
    "hub": frozenset({"rim"}),
    "brake_discs": frozenset({"hub"}),
}


def _require_keys(task: TaskSpec, expected: frozenset[str]):
    spec = task.specification
    if not isinstance(spec, dict):
        raise PlanningError(f"unsupported_specification:{task.task_id}")
    keys = frozenset(spec)
    if keys != expected:
        raise PlanningError(f"unsupported_specification:{task.task_id}")


def _positive_number(value, name):
    if type(value) not in (int, float) or value <= 0:
        raise PlanningError(f"unsupported_specification:{name}")


def validate_planned_specifications(tasks: list[TaskSpec]):
    for task in tasks:
        component = task.component
        if task.kind == "verification" and component == "assembly":
            _require_keys(task, SPEC_SCHEMAS["assembly"])
            checks = task.specification["checks"]
            if not isinstance(checks, (list, tuple)) or not checks:
                raise PlanningError(f"unsupported_specification:{task.task_id}")
            continue
        if component not in SPEC_SCHEMAS:
            raise PlanningError(f"unsupported_component:{task.task_id}")
        _require_keys(task, SPEC_SCHEMAS[component])
        spec = task.specification
        if component in ("tyre", "rim", "hub"):
            _positive_number(spec["outside_diameter_m"], task.task_id)
            _positive_number(spec["width_m"], task.task_id)
        if component == "tyre":
            centre = spec["centre_m"]
            if not isinstance(centre, list) or len(centre) != 3:
                raise PlanningError(f"unsupported_specification:{task.task_id}")
        if component == "rim":
            _positive_number(spec["bore_diameter_m"], task.task_id)
        if component == "hub":
            if spec["mounts_on"] not in MOUNTS_ON["hub"]:
                raise PlanningError(f"unsupported_specification:{task.task_id}")
        if component == "brake_discs":
            if spec["count"] != 2:
                raise PlanningError(f"unsupported_specification:{task.task_id}")
            _positive_number(spec["diameter_m"], task.task_id)
            _positive_number(spec["thickness_m"], task.task_id)
            if spec["mounts_on"] not in MOUNTS_ON["brake_discs"]:
                raise PlanningError(f"unsupported_specification:{task.task_id}")


def dimensions_from_specification(task: TaskSpec):
    spec = task.specification
    if task.component == "tyre":
        dims = Dimensions(spec["outside_diameter_m"], spec["width_m"])
    elif task.component == "rim":
        dims = RimDimensions(spec["outside_diameter_m"], spec["width_m"])
    elif task.component == "hub":
        dims = HubDimensions(spec["outside_diameter_m"], spec["width_m"])
    elif task.component == "brake_discs":
        dims = BrakeDiscDimensions(spec["diameter_m"], spec["thickness_m"])
    else:
        return None
    return dims


def acceptance_specification(task: TaskSpec) -> TyreSpec | None:
    spec = task.specification
    if task.component == "tyre":
        diameter = spec["outside_diameter_m"]
        width = spec["width_m"]
        return TyreSpec(
            extents_m=(diameter, width, diameter),
            center_m=tuple(spec["centre_m"]),
        )
    if task.component == "rim":
        diameter = spec["outside_diameter_m"]
        width = spec["width_m"]
        return TyreSpec(extents_m=(diameter, width, diameter))
    if task.component == "hub":
        diameter = spec["outside_diameter_m"]
        width = spec["width_m"]
        return TyreSpec(extents_m=(diameter, width, diameter))
    if task.component == "brake_discs":
        diameter = spec["diameter_m"]
        thickness = spec["thickness_m"]
        return TyreSpec(extents_m=(diameter, thickness, diameter))
    return None


def bind_brake_disc_scene(task: TaskSpec, scene, side: str):
    bind_specification_to_scene(task, scene)
    axial_offset = 0.03 if side == "left" else -0.03
    acceptance = acceptance_specification(task)
    if acceptance is not None:
        scene.spec = TyreSpec(
            extents_m=acceptance.extents_m,
            center_m=(2.0, axial_offset, 0.30),
        )
    return scene


def bind_specification_to_scene(task: TaskSpec, scene):
    dims = dimensions_from_specification(task)
    if dims is not None:
        scene.initial_proposal = dims
    acceptance = acceptance_specification(task)
    if acceptance is not None:
        scene.spec = acceptance
    return scene