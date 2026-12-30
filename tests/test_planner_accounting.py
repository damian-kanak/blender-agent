"""Planner usage and cost fields on hierarchical reports (simulation, no paid API)."""
import asyncio
from decimal import Decimal

import pytest

from blender_agent.agents import hierarchical_planning
from blender_agent.planning.providers import SimulatedPlanningProvider, motorcycle_front_wheel_plan
from blender_agent.planning.task_graph import TaskSpec


def test_successful_simulation_run_records_zero_cost_planning_usage(tmp_path):
    report = asyncio.run(hierarchical_planning.run_hierarchical_plan(
        tmp_path / "plan-ok",
        approve=lambda question: False,
    ))
    assert report["status"] == "success"
    assert report["planning_responses"] == 1
    assert report["planning_settled_cost_usd"] == "0.00"
    assert report["modelling_paid_responses"] == 0
    assert report["modelling_settled_cost_usd"] == "0.00"
    assert report["paid_responses"] == 1
    assert Decimal(report["settled_cost_usd"]) == 0
    assert report["plan"]["planning_request"]["source"] == "simulation"


def test_failed_spec_validation_retains_planning_usage_without_modelling(tmp_path):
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
        settled_cost_usd = "0.0123"

        async def decompose(self, instruction):
            return [bad, *tasks[1:]]

    report = asyncio.run(hierarchical_planning.run_hierarchical_plan(
        tmp_path / "plan-fail",
        planning_provider=BadProvider(),
        approve=lambda question: False,
    ))
    assert report["status"] == "failed"
    assert report["planning_responses"] == 1
    assert report["planning_settled_cost_usd"] == "0.0123"
    assert report["paid_responses"] == 1
    assert report["modelling_settled_cost_usd"] == "0.00"
    assert not report.get("components")