import asyncio
import json
from pathlib import Path

import pytest

from blender_agent.agents import hierarchical_planning
from blender_agent.planning.planner_agent import PlannerAgent
from blender_agent.planning.providers import SimulatedPlanningProvider
from blender_agent.planning.task_graph import TaskSpec, validate_task_graph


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
    assert report["paid_responses"] == 0
    assert report["components"]["tyre"]["status"] == "success"
    assert report["components"]["rim"]["status"] == "success"
    assert report["assembly"]["passed"] is True
    assert report["tasks"]["brake_discs"]["status"] == "success"
    assert (tmp_path / "run-19a" / "report.json").is_file()
    assert (tmp_path / "run-19a" / "angles_0.png").is_file()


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