"""Wheel plan execution through the coordinator using 19A simulation agents."""
import asyncio
import json
from pathlib import Path

import pytest

from blender_agent.agents import hierarchical_planning
from blender_agent.coordination.wheel_agents import (
    WheelAssemblyVerificationAgent,
    WheelBrakeDiscModellingAgent,
    WheelComponentModellingAgent,
    run_coordinated_wheel_simulation,
)
from blender_agent.planning.providers import MOTORCYCLE_FRONT_WHEEL, motorcycle_front_wheel_plan


def test_coordinated_wheel_simulation_succeeds_offline(tmp_path):
    run_dir = tmp_path / "coord-wheel"
    report, state = asyncio.run(run_coordinated_wheel_simulation(
        run_dir,
        run_id="b6-wheel",
        instruction=MOTORCYCLE_FRONT_WHEEL,
    ))
    assert report.status == "success"
    assert set(report.outcomes) == {"tyre", "rim", "assembly_fit", "hub", "brake_discs"}
    assert report.outcomes["tyre"].result.agent_id == WheelComponentModellingAgent.agent_id
    assert report.outcomes["rim"].result.agent_id == WheelComponentModellingAgent.agent_id
    assert report.outcomes["hub"].result.agent_id == WheelComponentModellingAgent.agent_id
    assert report.outcomes["assembly_fit"].result.agent_id == WheelAssemblyVerificationAgent.agent_id
    assert report.outcomes["brake_discs"].result.agent_id == WheelBrakeDiscModellingAgent.agent_id
    assert report.outcomes["assembly_fit"].result.outputs["assembly_passed"] is True
    assert (run_dir / "tyre" / "report.json").is_file()
    assert (run_dir / "assembly.json").is_file()
    assert state.component_reports["tyre"]["status"] == "success"
    tyre_attempt = state.component_reports["tyre"]["attempts"][0]
    assert tyre_attempt["geometry"]["measurement_source"] == "analytical_simulation"
    assert tyre_attempt["proposal"]["diameter_m"] == pytest.approx(0.60)


def test_coordinator_invokes_19a_modelling_and_assembly_functions(tmp_path, monkeypatch):
    calls: list[str] = []
    real_component = hierarchical_planning.run_component_task
    real_assembly = hierarchical_planning.run_assembly_verification
    real_brakes = hierarchical_planning.run_brake_discs

    async def track_component(*args, **kwargs):
        task = kwargs.get("task") if "task" in kwargs else args[1]
        calls.append(f"component:{task.task_id}")
        return await real_component(*args, **kwargs)

    async def track_assembly(*args, **kwargs):
        calls.append("assembly")
        return await real_assembly(*args, **kwargs)

    async def track_brakes(*args, **kwargs):
        task = kwargs.get("task") if "task" in kwargs else args[1]
        calls.append(f"brake_discs:{task.task_id}")
        return await real_brakes(*args, **kwargs)

    monkeypatch.setattr(hierarchical_planning, "run_component_task", track_component)
    monkeypatch.setattr(hierarchical_planning, "run_assembly_verification", track_assembly)
    monkeypatch.setattr(hierarchical_planning, "run_brake_discs", track_brakes)

    run_dir = tmp_path / "wired"
    report, _ = asyncio.run(run_coordinated_wheel_simulation(
        run_dir,
        run_id="invoke-check",
        tasks=motorcycle_front_wheel_plan("wheel"),
    ))
    assert report.status == "success"
    assert calls == [
        "component:tyre",
        "component:rim",
        "assembly",
        "component:hub",
        "brake_discs:brake_discs",
    ]


def test_coordinated_wheel_rejects_placeholder_agent_ids(tmp_path):
    """Placeholder RecordingAgent ids must not appear when 19A agents are registered."""
    from blender_agent.coordination.coordinator import run_coordinated_tasks
    from tests.test_task_coordination import RecordingAgent

    bad_report = asyncio.run(run_coordinated_tasks(
        run_id="placeholder",
        tasks=motorcycle_front_wheel_plan("wheel")[:2],
        agents=[RecordingAgent(agent_id="placeholder-recorder")],
    ))
    assert bad_report.outcomes["tyre"].result.agent_id == "placeholder-recorder"

    good_report, _ = asyncio.run(run_coordinated_wheel_simulation(
        tmp_path / "real-agents",
        run_id="real-agents",
        tasks=motorcycle_front_wheel_plan("wheel")[:1],
    ))
    assert good_report.outcomes["tyre"].result.agent_id == WheelComponentModellingAgent.agent_id
    component_report = json.loads(
        (tmp_path / "real-agents" / "tyre" / "report.json").read_text(encoding="utf-8"),
    )
    assert component_report["status"] == "success"