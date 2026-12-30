"""Provider-agnostic planning backends."""
from __future__ import annotations

import json
from typing import Protocol

from blender_agent.agents.assembly import RIM_INSTRUCTION
from blender_agent.blender.orchestration import INSTRUCTION
from blender_agent.blender.front_wheel import BRAKE_DISCS_INSTRUCTION, HUB_INSTRUCTION
from blender_agent.planning.task_graph import TaskSpec

MOTORCYCLE_FRONT_WHEEL = (
    "Create a motorcycle front wheel with a tyre, rim, hub and brake discs."
)


class PlanningProvider(Protocol):
    async def decompose(self, instruction: str) -> list[TaskSpec]:
        ...


def motorcycle_front_wheel_plan(_instruction: str) -> list[TaskSpec]:
    tyre_spec = {"outside_diameter_m": 0.60, "width_m": 0.12, "centre_m": [2, 0, 0.30]}
    rim_spec = {"outside_diameter_m": 0.36, "bore_diameter_m": 0.32, "width_m": 0.09}
    hub_spec = {"outside_diameter_m": 0.12, "width_m": 0.08, "mounts_on": "rim"}
    disc_spec = {"count": 2, "diameter_m": 0.28, "thickness_m": 0.005, "mounts_on": "hub"}
    return [
        TaskSpec(
            task_id="tyre",
            kind="component",
            component="tyre",
            instruction=INSTRUCTION,
            dependencies=(),
            specification=tyre_spec,
            verification_criteria=("geometry_spec_matches", "inventory_delta"),
        ),
        TaskSpec(
            task_id="rim",
            kind="component",
            component="rim",
            instruction=RIM_INSTRUCTION,
            dependencies=(),
            specification=rim_spec,
            verification_criteria=("geometry_spec_matches", "inventory_delta"),
        ),
        TaskSpec(
            task_id="assembly_fit",
            kind="verification",
            component="assembly",
            instruction="Verify tyre and rim assembly fit within tolerance.",
            dependencies=("tyre", "rim"),
            specification={"checks": ("component_bounds", "coaxial_alignment", "radial_fit")},
            verification_criteria=("assembly_passed",),
        ),
        TaskSpec(
            task_id="hub",
            kind="component",
            component="hub",
            instruction=HUB_INSTRUCTION,
            dependencies=("rim", "assembly_fit"),
            specification=hub_spec,
            verification_criteria=("geometry_spec_matches", "inventory_delta"),
        ),
        TaskSpec(
            task_id="brake_discs",
            kind="component",
            component="brake_discs",
            instruction=BRAKE_DISCS_INSTRUCTION,
            dependencies=("hub",),
            specification=disc_spec,
            verification_criteria=("disc_count", "mounted_on_hub"),
        ),
    ]


_ZERO_USAGE = {
    "paid_responses": 0,
    "input_tokens": 0,
    "output_tokens": 0,
    "settled_cost_usd": "0.00",
    "gateway_called": False,
}


class SimulatedPlanningProvider:
    """Deterministic decomposition for the initial motorcycle scenario."""

    def planning_usage(self) -> dict:
        return dict(_ZERO_USAGE)

    async def decompose(self, instruction: str) -> list[TaskSpec]:
        text = instruction.strip().lower()
        if "motorcycle" not in text or "wheel" not in text:
            raise ValueError("Offline planner only supports the motorcycle front wheel scenario")
        return motorcycle_front_wheel_plan(instruction)


class ModelPlanningProvider:
    """Optional LLM-backed planner; requires approval before any paid request."""

    def __init__(self, gateway, approve):
        self.gateway = gateway
        self.approve = approve
        self._usage = dict(_ZERO_USAGE)

    def planning_usage(self) -> dict:
        return dict(self._usage)

    async def decompose(self, instruction: str) -> list[TaskSpec]:
        prompt = (
            "Return only JSON: {\"tasks\": [{\"task_id\": str, \"kind\": str, "
            "\"component\": str|null, \"instruction\": str, \"dependencies\": [str], "
            "\"specification\": object, \"verification_criteria\": [str]}]}. "
            f"Decompose: {instruction}"
        )
        if not self.approve(
            "Authorize one billed text request for hierarchical task decomposition?"
        ):
            raise PermissionError("planning_approval_declined")
        response = await self.gateway.generate(
            agent="planner", prompt=prompt, max_output_tokens=2048,
        )
        cost = self.gateway.pricing.calculate(response.input_tokens, response.output_tokens)
        self._usage = {
            "paid_responses": 1,
            "input_tokens": response.input_tokens,
            "output_tokens": response.output_tokens,
            "settled_cost_usd": str(cost),
            "gateway_called": True,
        }
        payload = json.loads(response.text)
        tasks = []
        for row in payload["tasks"]:
            tasks.append(TaskSpec(
                task_id=row["task_id"],
                kind=row["kind"],
                instruction=row["instruction"],
                dependencies=tuple(row.get("dependencies") or ()),
                component=row.get("component"),
                specification=row.get("specification") or {},
                verification_criteria=tuple(row.get("verification_criteria") or ()),
            ))
        return tasks


def plan_document(instruction: str, tasks: list[TaskSpec], *, source: str) -> dict:
    return {
        "instruction": instruction,
        "source": source,
        "tasks": [
            {
                "task_id": task.task_id,
                "kind": task.kind,
                "component": task.component,
                "instruction": task.instruction,
                "dependencies": list(task.dependencies),
                "specification": task.specification,
                "verification_criteria": list(task.verification_criteria),
            }
            for task in tasks
        ],
    }