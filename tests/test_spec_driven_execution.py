"""Specification-driven execution behaviour (PR #13 scope)."""
import asyncio
import math
from unittest.mock import AsyncMock

import pytest

from blender_agent.agents import hierarchical_planning
from blender_agent.blender.wheel import WheelPart
from blender_agent.planning.providers import SimulatedPlanningProvider, motorcycle_front_wheel_plan
from blender_agent.planning.specifications import bind_specification_to_scene
from blender_agent.planning.task_graph import TaskSpec


def profile_outer_diameter_m(points, center_x, center_z):
    return 2 * max(math.hypot(x - center_x, z - center_z) for x, _, z in points)


def tyre_task(diameter_m: float) -> TaskSpec:
    template = motorcycle_front_wheel_plan("wheel")[0]
    return TaskSpec(
        task_id=template.task_id,
        kind=template.kind,
        component=template.component,
        instruction=template.instruction,
        dependencies=template.dependencies,
        specification={**template.specification, "outside_diameter_m": diameter_m},
        verification_criteria=template.verification_criteria,
    )


def test_changing_planned_dimension_changes_geometry_and_acceptance_target(tmp_path):
    profiles = {}
    summaries = []

    async def run_tyres():
        for diameter in (0.55, 0.60):
            scene = WheelPart(None, None, {}, "tyre")
            bind_specification_to_scene(tyre_task(diameter), scene)
            assert scene.spec.extents_m[0] == diameter
            assert scene.initial_proposal.diameter_m == diameter
            await scene.apply(scene.initial_proposal)
            points = scene.simulated_profile_points()
            profiles[diameter] = points
            cx, _, cz = scene.spec.center_m
            profile_od = profile_outer_diameter_m(points, cx, cz)
            geometry = await scene.measure()
            summaries.append((diameter, profile_od, geometry))

    asyncio.run(run_tyres())
    assert profiles[0.55] != profiles[0.60]
    od_55 = profile_outer_diameter_m(profiles[0.55], 2.0, 0.30)
    od_60 = profile_outer_diameter_m(profiles[0.60], 2.0, 0.30)
    assert od_55 == pytest.approx(0.55, abs=0.01)
    assert od_60 == pytest.approx(0.60, abs=0.01)
    assert od_55 < od_60
    for diameter, profile_od, geometry in summaries:
        assert profile_od == pytest.approx(diameter, abs=0.01)
        assert geometry["extent_checks"]["X"]["expected_m"] == diameter
        assert geometry["extent_checks"]["X"]["actual_m"] == pytest.approx(diameter, abs=0.01)
        assert geometry["spec_matches"] is True


def test_unsupported_specification_fails_before_scene_mutation(tmp_path, monkeypatch):
    tasks = motorcycle_front_wheel_plan("wheel")
    bad = TaskSpec(
        task_id=tasks[0].task_id,
        kind=tasks[0].kind,
        component=tasks[0].component,
        instruction=tasks[0].instruction,
        dependencies=tasks[0].dependencies,
        specification={**tasks[0].specification, "unsupported_field": True},
        verification_criteria=tasks[0].verification_criteria,
    )

    class BadProvider(SimulatedPlanningProvider):
        async def decompose(self, instruction):
            return [bad, *tasks[1:]]

    apply_calls = []
    from blender_agent.blender.experimental_tyre import TyreScene

    real_apply = TyreScene.apply

    async def track_apply(self, dimensions):
        apply_calls.append(self.target)
        return await real_apply(self, dimensions)

    monkeypatch.setattr(WheelPart, "apply", track_apply)
    run_loop = AsyncMock(side_effect=AssertionError("run_loop must not run"))
    monkeypatch.setattr(hierarchical_planning, "run_loop", run_loop)

    report = asyncio.run(hierarchical_planning.run_hierarchical_plan(
        tmp_path / "no-mutation",
        planning_provider=BadProvider(),
        approve=lambda question: False,
    ))
    assert report["status"] == "failed"
    assert report["stage"] == "planning"
    assert "unsupported_specification" in report["reason"]
    assert apply_calls == []
    run_loop.assert_not_awaited()
    assert not report.get("components")
    assert not report.get("tasks")