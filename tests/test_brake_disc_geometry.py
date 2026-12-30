"""Brake discs must be measured meshes, not inventory placeholders."""
import asyncio

import pytest

from blender_agent.agents import hierarchical_planning
from blender_agent.blender.front_wheel import BrakeDiscScene
from blender_agent.planning.providers import motorcycle_front_wheel_plan
from blender_agent.planning.specifications import bind_brake_disc_scene


def test_brake_disc_simulation_centre_follows_axial_offset():
    task = next(t for t in motorcycle_front_wheel_plan("wheel") if t.component == "brake_discs")
    scene = BrakeDiscScene(None, None, {}, "left")
    bind_brake_disc_scene(task, scene, "left")
    asyncio.run(scene.apply(scene.initial_proposal))
    geometry = asyncio.run(scene.measure())
    assert geometry["center_checks"]["Y"]["expected_m"] == pytest.approx(0.03)
    assert geometry["center_checks"]["Y"]["passed"] is True


def test_brake_disc_scene_matches_planned_specification():
    task = next(t for t in motorcycle_front_wheel_plan("wheel") if t.component == "brake_discs")
    scene = BrakeDiscScene(None, None, {}, "left")
    bind_brake_disc_scene(task, scene, "left")
    assert scene.spec.extents_m[0] == pytest.approx(0.28)
    assert scene.initial_proposal.diameter_m == pytest.approx(0.28)


def test_hierarchical_run_models_two_measured_brake_discs(tmp_path):
    report = asyncio.run(hierarchical_planning.run_hierarchical_plan(
        tmp_path / "with-discs",
        approve=lambda question: False,
    ))
    assert report["status"] == "success"
    task = report["tasks"]["brake_discs"]
    assert task["status"] == "success"
    assert task["disc_count"] == 2
    for side in ("left", "right"):
        component = report["components"][f"brake_disc_{side}"]
        geometry = component["attempts"][0]["geometry"]
        assert geometry["spec_matches"] is True
        assert geometry["extent_checks"]["X"]["expected_m"] == pytest.approx(0.28, abs=0.01)
        assert geometry["measurement_source"] == "analytical_simulation"