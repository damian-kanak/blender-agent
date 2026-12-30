"""Planner usage and cost fields on hierarchical reports (simulation, no paid API)."""
import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from blender_agent.agents import hierarchical_planning
from blender_agent.budget.ledger import SpendingLedger
from blender_agent.budget.pricing import ModelPricing
from blender_agent.llm.gateway import ModelGateway, ModelResponse
from blender_agent.planning.planner_agent import PlannerAgent
from blender_agent.planning.providers import (
    MOTORCYCLE_FRONT_WHEEL,
    ModelPlanningProvider,
    SimulatedPlanningProvider,
    motorcycle_front_wheel_plan,
)
from blender_agent.planning.task_graph import PlanningError, TaskSpec


def planning_gateway(tmp_path, *, text="not-json", input_tokens=50, output_tokens=10):
    provider = SimpleNamespace(
        generate=AsyncMock(return_value=ModelResponse(text, input_tokens, output_tokens)),
    )
    pricing = ModelPricing(Decimal("2"), Decimal("10"))
    ledger = SpendingLedger(tmp_path / "planning.db")
    gateway = ModelGateway(
        provider, ledger, pricing, model="fake", limit=Decimal("1"),
    )
    expected_cost = pricing.calculate(input_tokens, output_tokens)
    return gateway, ledger, provider, expected_cost


def test_successful_simulation_run_records_zero_paid_requests(tmp_path):
    report = asyncio.run(hierarchical_planning.run_hierarchical_plan(
        tmp_path / "plan-ok",
        approve=lambda question: False,
    ))
    assert report["status"] == "success"
    assert report["planning_responses"] == 1
    assert report["planning_paid_responses"] == 0
    assert report["planning_settled_cost_usd"] == "0.00"
    assert report["modelling_paid_responses"] == 0
    assert report["modelling_settled_cost_usd"] == "0.00"
    assert report["paid_responses"] == 0
    assert Decimal(report["settled_cost_usd"]) == 0
    assert report["plan"]["planning_request"]["source"] == "simulation"
    assert report["plan"]["planning_request"]["input_tokens"] == 0


def test_failed_spec_validation_records_zero_paid_requests(tmp_path):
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

    report = asyncio.run(hierarchical_planning.run_hierarchical_plan(
        tmp_path / "plan-fail",
        planning_provider=BadProvider(),
        approve=lambda question: False,
    ))
    assert report["status"] == "failed"
    assert report["planning_responses"] == 1
    assert report["planning_paid_responses"] == 0
    assert report["planning_settled_cost_usd"] == "0.00"
    assert report["paid_responses"] == 0
    assert report["modelling_settled_cost_usd"] == "0.00"
    assert not report.get("components")


def test_paid_planning_records_gateway_usage_and_ledger(tmp_path):
    gateway, ledger, provider, expected_cost = planning_gateway(
        tmp_path,
        text=json.dumps({"tasks": [
            {
                "task_id": row.task_id,
                "kind": row.kind,
                "component": row.component,
                "instruction": row.instruction,
                "dependencies": list(row.dependencies),
                "specification": row.specification,
                "verification_criteria": list(row.verification_criteria),
            }
            for row in motorcycle_front_wheel_plan("wheel")
        ]}),
    )
    planner = PlannerAgent(
        paid=True,
        approve=lambda _question: True,
        provider=ModelPlanningProvider(gateway, lambda _question: True),
    )
    document, _order = asyncio.run(planner.plan(MOTORCYCLE_FRONT_WHEEL))
    assert document["source"] == "model"
    assert planner.planning_paid_responses == 1
    assert planner.planning_cost == expected_cost
    request = document["planning_request"]
    assert request["input_tokens"] == 50
    assert request["output_tokens"] == 10
    assert Decimal(request["settled_cost_usd"]) == expected_cost
    totals = ledger.totals()
    assert totals["spent"] == expected_cost
    assert totals["reserved"] == 0
    provider.generate.assert_awaited_once()


def test_paid_planning_invalid_json_still_records_gateway_cost(tmp_path):
    gateway, ledger, provider, expected_cost = planning_gateway(tmp_path)
    planner = PlannerAgent(
        paid=True,
        approve=lambda _question: True,
        provider=ModelPlanningProvider(gateway, lambda _question: True),
    )
    with pytest.raises(json.JSONDecodeError):
        asyncio.run(planner.plan("Create a motorcycle front wheel."))
    assert planner.planning_paid_responses == 1
    assert planner.planning_cost == expected_cost
    assert ledger.totals()["spent"] == expected_cost
    assert ledger.totals()["reserved"] == 0
    provider.generate.assert_awaited_once()


def test_paid_planning_invalid_graph_records_cost_before_planning_error(tmp_path):
    gateway, ledger, _, expected_cost = planning_gateway(
        tmp_path,
        text=json.dumps({"tasks": [{
            "task_id": "orphan",
            "kind": "component",
            "component": "tyre",
            "instruction": "x",
            "dependencies": ["missing"],
            "specification": {},
            "verification_criteria": [],
        }]}),
    )
    planner = PlannerAgent(
        paid=True,
        approve=lambda _question: True,
        provider=ModelPlanningProvider(gateway, lambda _question: True),
    )
    with pytest.raises(PlanningError):
        asyncio.run(planner.plan("Create a motorcycle front wheel."))
    assert planner.planning_paid_responses == 1
    assert planner.planning_cost == expected_cost
    assert ledger.totals()["spent"] == expected_cost