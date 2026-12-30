"""Planner agent: decompose instructions into validated task graphs."""
from blender_agent.agents.modeller import configured_gateway
from blender_agent.planning.providers import ModelPlanningProvider, SimulatedPlanningProvider, plan_document
from blender_agent.planning.task_graph import TaskSpec, validate_task_graph


class PlannerAgent:
    def __init__(self, *, paid=False, approve=lambda question: False, provider=None):
        self.paid = paid
        self.approve = approve
        if provider is not None:
            self.provider = provider
        elif paid:
            self.provider = ModelPlanningProvider(configured_gateway(), approve)
        else:
            self.provider = SimulatedPlanningProvider()

    async def plan(self, instruction: str) -> tuple[dict, list[TaskSpec]]:
        tasks = await self.provider.decompose(instruction)
        order = validate_task_graph(tasks)
        source = "model" if self.paid else "simulation"
        document = plan_document(instruction, order, source=source)
        document["execution_order"] = [task.task_id for task in order]
        return document, order