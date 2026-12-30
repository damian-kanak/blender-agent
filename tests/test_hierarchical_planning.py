import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from blender_agent.agents import hierarchical_planning, supervised
from blender_agent.blender.front_wheel import HubScene
from blender_agent.blender.wheel import RimScene, WheelPart
from blender_agent.planning.planner_agent import PlannerAgent
from blender_agent.planning.providers import SimulatedPlanningProvider, motorcycle_front_wheel_plan
from blender_agent.planning.task_graph import TaskSpec, validate_task_graph


def png_header():
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xdb\x00\x00\x00\x00IEND\xaeB`\x82"


def test_planner_generates_motorcycle_task_graph():
    async def run():
        agent = PlannerAgent(provider=SimulatedPlanningProvider())
        from blender_agent.planning.providers import MOTORCYCLE_FRONT_WHEEL

        return await agent.plan(MOTORCYCLE_FRONT_WHEEL)

    document, order = asyncio.run(run())
    assert document["source"] == "simulation"
    assert {task.task_id for task in order} == {
        "tyre", "rim", "assembly_fit", "hub", "brake_discs",
    }
    hub = next(task for task in order if task.task_id == "hub")
    assert "assembly_fit" in hub.dependencies


def test_offline_hierarchical_wheel_run(tmp_path):
    report = asyncio.run(hierarchical_planning.run_hierarchical_plan(
        tmp_path / "run-19a",
        approve=lambda question: False,
    ))
    assert report["status"] == "success"
    assert report["planning_mode"] == "simulation"
    assert report["model_mode"] == "simulation"
    assert report["planning_responses"] == 1
    assert report["planning_settled_cost_usd"] == "0.00"
    assert report["planning_paid_responses"] == 0
    assert report["paid_responses"] == 0
    assert report["components"]["tyre"]["status"] == "success"
    assert report["components"]["rim"]["status"] == "success"
    assert report["assembly"]["passed"] is True
    assert report["tasks"]["brake_discs"]["status"] == "success"
    assert (tmp_path / "run-19a" / "report.json").is_file()
    assert report["preview_source"] == "simulation_placeholder_png"
    assert (tmp_path / "run-19a" / "angles_0.png").is_file()
    tyre_attempt = report["components"]["tyre"]["attempts"][0]
    assert tyre_attempt["geometry"]["measurement_source"] == "analytical_simulation"
    assert tyre_attempt["inventory_observation"]["source"] == "simulated_registry"
    assert report["components"]["tyre"]["attempts"][0]["proposal"]["diameter_m"] == pytest.approx(0.60)


def test_skips_dependents_when_prerequisite_fails(tmp_path, monkeypatch):
    real_loop = hierarchical_planning.run_loop

    async def rim_fails(*args, **kwargs):
        component = kwargs.get("component")
        if component is not None and component.kind == "rim":
            run_dir = args[0]
            run_dir.mkdir(parents=True, exist_ok=True)
            payload = {"status": "failed", "reason": "injected_failure", "attempts": []}
            (run_dir / "report.json").write_text(json.dumps(payload))
            return payload
        return await real_loop(*args, **kwargs)

    monkeypatch.setattr(hierarchical_planning, "run_loop", rim_fails)
    report = asyncio.run(hierarchical_planning.run_hierarchical_plan(
        tmp_path / "failed-rim",
        approve=lambda question: False,
    ))
    assert report["tasks"]["rim"]["status"] == "failed"
    assert report["tasks"]["assembly_fit"]["status"] == "skipped"
    assert report["tasks"]["hub"]["status"] == "skipped"
    assert report["tasks"]["brake_discs"]["status"] == "skipped"
    assert report["tasks"]["assembly_fit"]["detail"]["blocked_by"] == ["rim"]


def test_paid_planning_requires_approval():
    async def run():
        agent = PlannerAgent(paid=True, approve=lambda question: False)
        from blender_agent.planning.providers import MOTORCYCLE_FRONT_WHEEL

        await agent.plan(MOTORCYCLE_FRONT_WHEEL)

    with pytest.raises(PermissionError):
        asyncio.run(run())


def test_unsupported_specification_stops_before_execution(tmp_path):
    tasks = motorcycle_front_wheel_plan("wheel")
    bad = tasks[0]
    bad = TaskSpec(
        task_id=bad.task_id,
        kind=bad.kind,
        component=bad.component,
        instruction=bad.instruction,
        dependencies=bad.dependencies,
        specification={**bad.specification, "unsupported_field": True},
        verification_criteria=bad.verification_criteria,
    )

    class BadProvider(SimulatedPlanningProvider):
        async def decompose(self, instruction):
            return [bad, *tasks[1:]]

    report = asyncio.run(hierarchical_planning.run_hierarchical_plan(
        tmp_path / "bad-spec",
        planning_provider=BadProvider(),
        approve=lambda question: False,
    ))
    assert report["status"] == "failed"
    assert report["stage"] == "planning"
    assert "unsupported_specification" in report["reason"]


def test_blender_mode_records_genuine_capture_metadata(tmp_path, monkeypatch):
    session = AsyncMock()
    good = {
        "spec_matches": True,
        "center_checks": {axis: {"passed": True, "error_m": 0} for axis in "XYZ"},
        "extent_checks": {axis: {"error_m": 0} for axis in "XYZ"},
    }

    async def apply(self, dimensions):
        self.dimensions = dimensions

    async def measure(self):
        return good

    for cls in (WheelPart, RimScene, HubScene):
        monkeypatch.setattr(cls, "apply", apply)
        monkeypatch.setattr(cls, "measure", measure)

    async def inventory(self):
        state = dict(self.simulated_inventory)
        if self.dimensions is not None:
            state[self.target] = "MESH"
        return state

    for cls in (WheelPart, RimScene, HubScene):
        monkeypatch.setattr(cls, "inventory", inventory)

    monkeypatch.setattr(
        hierarchical_planning,
        "assembly_points",
        AsyncMock(side_effect=lambda parts: [part.simulated_points() for part in parts]),
    )

    async def capture(_session, _names, folder):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "angles_0.png"
        path.write_bytes(png_header())
        (folder / "caption.txt").write_text("targeted capture", encoding="utf-8")
        return [path]

    monkeypatch.setattr(hierarchical_planning, "capture_target", capture)
    monkeypatch.setattr(supervised, "capture_target", capture)
    report = asyncio.run(hierarchical_planning.run_hierarchical_plan(
        tmp_path / "blender-run",
        session=session,
        scene_id=42,
        approve=lambda _: True,
    ))
    assert report["scene_mode"] == "blender"
    assert report["status"] == "success"
    assert report["preview_source"] == "blender_targeted_capture"
    assert "angles_0.png" in report["previews"]
    geometry = report["components"]["rim"]["attempts"][0]["geometry"]
    assert geometry["measurement_source"] == "blender_geometry_inspector"


def test_prepare_pr_evidence_compatible_report(tmp_path):
    run = tmp_path / "evidence-run"
    report = asyncio.run(hierarchical_planning.run_hierarchical_plan(
        run, approve=lambda question: False,
    ))
    assert report["status"] == "success"
    path = run / "report.json"
    data = json.loads(path.read_text())
    for kind in ("tyre", "rim", "hub"):
        attempts = data["components"][kind]["attempts"]
        assert any(a.get("geometry", {}).get("spec_matches") for a in attempts)
    assert data.get("assembly", {}).get("passed") is True