"""Planner agent: decompose instructions into validated task graphs."""
import time
from decimal import Decimal

from blender_agent.agents.modeller import configured_gateway
from blender_agent.planning.providers import ModelPlanningProvider, SimulatedPlanningProvider, plan_document
from blender_agent.planning.specifications import validate_planned_specifications
from blender_agent.planning.task_graph import TaskSpec, validate_task_graph


class PlannerAgent:
    def __init__(self, *, paid=False, approve=lambda question: False, provider=None):
        self.paid = paid
        self.approve = approve
        self.planning_responses = 0
        self.planning_paid_responses = 0
        self.planning_cost = Decimal("0.00")
        self.planning_seconds = 0.0
        self.last_planning_request = None
        if provider is not None:
            self.provider = provider
        elif paid:
            self.provider = ModelPlanningProvider(configured_gateway(), approve)
        else:
            self.provider = SimulatedPlanningProvider()

    def _record_planning_usage(self, *, decompose_completed: bool):
        usage = (
            self.provider.planning_usage()
            if hasattr(self.provider, "planning_usage")
            else dict(paid_responses=0, input_tokens=0, output_tokens=0, settled_cost_usd="0.00")
        )
        self.planning_paid_responses = int(usage.get("paid_responses", 0))
        self.planning_cost = Decimal(str(usage.get("settled_cost_usd", "0.00")))
        if decompose_completed or self.planning_paid_responses:
            self.planning_responses = 1

    async def plan(self, instruction: str) -> tuple[dict, list[TaskSpec]]:
        started = time.perf_counter()
        tasks = None
        error = None
        try:
            tasks = await self.provider.decompose(instruction)
        except Exception as exc:
            error = exc
        finally:
            self._record_planning_usage(decompose_completed=tasks is not None)
        elapsed = time.perf_counter() - started
        self.planning_seconds = elapsed
        self.last_planning_request = {
            "source": "model" if self.paid else "simulation",
            "input_tokens": (
                self.provider.planning_usage().get("input_tokens", 0)
                if hasattr(self.provider, "planning_usage")
                else 0
            ),
            "output_tokens": (
                self.provider.planning_usage().get("output_tokens", 0)
                if hasattr(self.provider, "planning_usage")
                else 0
            ),
            "settled_cost_usd": str(self.planning_cost),
            "planning_seconds": elapsed,
        }
        if error is not None:
            raise error
        order = validate_task_graph(tasks)
        validate_planned_specifications(order)
        source = "model" if self.paid else "simulation"
        document = plan_document(instruction, order, source=source)
        document["execution_order"] = [task.task_id for task in order]
        document["planning_request"] = self.last_planning_request
        return document, order

    def usage_summary(self) -> dict:
        return {
            "planning_responses": self.planning_responses,
            "planning_paid_responses": self.planning_paid_responses,
            "planning_settled_cost_usd": str(self.planning_cost),
            "planning_seconds": self.planning_seconds,
            "planning_request": self.last_planning_request,
        }