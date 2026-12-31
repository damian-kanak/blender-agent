"""Coordinated wheel assembly in Blender mode (mocked transport)."""
import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from blender_agent.agents import hierarchical_planning, supervised
from blender_agent.blender.front_wheel import BrakeDiscScene, HubScene
from blender_agent.blender.wheel import RimScene, WheelPart
from blender_agent.coordination.wheel_blender import LiveWheelExecutionError, run_coordinated_wheel_assembly
from blender_agent.planning.providers import SimulatedPlanningProvider, motorcycle_front_wheel_plan
from blender_agent.planning.task_graph import PlanningError, TaskSpec
from tests.test_hierarchical_planning import png_header


def _monkeypatch_successful_blender_measure(monkeypatch):
    good = {
        "spec_matches": True,
        "center_checks": {axis: {"passed": True, "error_m": 0} for axis in "XYZ"},
        "extent_checks": {axis: {"error_m": 0} for axis in "XYZ"},
    }

    async def apply(self, dimensions):
        self.dimensions = dimensions

    async def measure(self):
        return good

    for cls in (WheelPart, RimScene, HubScene, BrakeDiscScene):
        monkeypatch.setattr(cls, "apply", apply)
        monkeypatch.setattr(cls, "measure", measure)

    async def inventory(self):
        state = dict(self.simulated_inventory)
        if self.dimensions is not None:
            state[self.target] = "MESH"
        return state

    for cls in (WheelPart, RimScene, HubScene, BrakeDiscScene):
        monkeypatch.setattr(cls, "inventory", inventory)

    monkeypatch.setattr(
        hierarchical_planning,
        "assembly_points",
        AsyncMock(side_effect=lambda parts: [part.simulated_points() for part in parts]),
    )


def _monkeypatch_capture(monkeypatch):
    async def capture(_session, names, folder):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "angles_0.png"
        path.write_bytes(png_header())
        (folder / "caption.txt").write_text(
            f"targeted capture for {','.join(names)}",
            encoding="utf-8",
        )
        return [path]

    import blender_agent.coordination.wheel_agents as wheel_agents
    import blender_agent.coordination.wheel_blender as wheel_blender

    monkeypatch.setattr(hierarchical_planning, "capture_target", capture)
    monkeypatch.setattr(supervised, "capture_target", capture)
    monkeypatch.setattr(wheel_agents, "capture_target", capture)
    monkeypatch.setattr(wheel_blender, "capture_target", capture)


def test_live_policy_rejects_checkpoint_and_retries(tmp_path):
    session = AsyncMock()
    tasks = motorcycle_front_wheel_plan("wheel")
    retry_task = TaskSpec(
        tasks[0].task_id,
        tasks[0].kind,
        tasks[0].instruction,
        tasks[0].dependencies,
        component=tasks[0].component,
        specification=tasks[0].specification,
        verification_criteria=tasks[0].verification_criteria,
        retry_safe=True,
    )
    with pytest.raises(LiveWheelExecutionError, match="wheel_restart_recovery_disabled"):
        asyncio.run(run_coordinated_wheel_assembly(
            tmp_path / "chk",
            run_id="policy",
            session=session,
            scene_id=7,
            tasks=tasks,
            checkpoint_dir=tmp_path / "checkpoint",
        ))
    with pytest.raises(LiveWheelExecutionError, match="wheel_restart_recovery_disabled"):
        asyncio.run(run_coordinated_wheel_assembly(
            tmp_path / "resume",
            run_id="policy",
            session=session,
            scene_id=7,
            tasks=tasks,
            resume=True,
        ))
    with pytest.raises(LiveWheelExecutionError, match="live_coordinator_retries_disabled"):
        asyncio.run(run_coordinated_wheel_assembly(
            tmp_path / "retry",
            run_id="policy",
            session=session,
            scene_id=7,
            tasks=[retry_task, *tasks[1:]],
        ))


def test_rejects_paid_modelling_before_execution(tmp_path):
    with pytest.raises(LiveWheelExecutionError, match="paid_modelling_disabled"):
        asyncio.run(run_coordinated_wheel_assembly(
            tmp_path / "paid",
            run_id="paid",
            paid=True,
        ))


def test_bad_specification_stops_before_scene_mutation(tmp_path, monkeypatch):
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

    async def track_apply(self, dimensions):
        apply_calls.append(self.target)
        return None

    monkeypatch.setattr(WheelPart, "apply", track_apply)
    with pytest.raises(PlanningError, match="unsupported_specification"):
        asyncio.run(run_coordinated_wheel_assembly(
            tmp_path / "bad-spec",
            run_id="bad",
            planning_provider=BadProvider(),
        ))
    assert apply_calls == []


def test_blender_coordinated_run_captures_five_meshes_and_assembly(tmp_path, monkeypatch):
    session = AsyncMock()
    _monkeypatch_successful_blender_measure(monkeypatch)
    _monkeypatch_capture(monkeypatch)

    _, state, document = asyncio.run(run_coordinated_wheel_assembly(
        tmp_path / "blender-coord",
        run_id="b6-blender",
        session=session,
        scene_id=99,
        approve=lambda _q: True,
    ))
    assert document["status"] == "success"
    assert document["scene_mode"] == "blender"
    assert document["planning_source"] == "simulated_provider"
    assert document["preview_source"] == "blender_targeted_capture"
    assert set(document["captures"]["meshes"]) == {
        "tyre", "rim", "hub", "brake_disc_left", "brake_disc_right",
    }
    assert document["captures"]["assembly"] is not None
    assert len(document["captures"]["assembly"]["targets"]) == 2
    assert (tmp_path / "blender-coord" / "coordination_report.json").is_file()
    saved = json.loads(
        (tmp_path / "blender-coord" / "coordination_report.json").read_text(encoding="utf-8"),
    )
    assert saved["coordination"]["status"] == "success"
    assert saved["components"]["tyre"]["status"] == "success"
    assert set(state.parts) >= {"tyre", "rim", "hub", "brake_disc_left", "brake_disc_right"}
    geometry = saved["components"]["rim"]["attempts"][0]["geometry"]
    assert geometry["measurement_source"] == "blender_geometry_inspector"