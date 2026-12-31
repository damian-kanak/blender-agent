"""19A modelling and assembly verification adapted to the TaskAgent contract."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

from blender_agent.agents import hierarchical_planning
from blender_agent.blender.observation import capture_target
from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.coordination.coordinator import run_coordinated_tasks
from blender_agent.planning.providers import MOTORCYCLE_FRONT_WHEEL, motorcycle_front_wheel_plan
from blender_agent.planning.specifications import validate_planned_specifications
from blender_agent.planning.task_graph import TaskSpec


@dataclass
class WheelSimulationState:
    run_dir: Path
    session: Any = None
    scene_id: int | None = None
    paid: bool = False
    approve: Callable[[str], bool] = field(default=lambda _question: False)
    parts: dict[str, Any] = field(default_factory=dict)
    inventory: dict[str, str] = field(default_factory=dict)
    component_reports: dict[str, Any] = field(default_factory=dict)

    @property
    def inventory_mode(self) -> str:
        return "simulated_registry" if self.session is None else "blender_snapshot"

    def modelling_report_stub(self) -> dict[str, Any]:
        return {"components": self.component_reports}


async def _capture_blender_mesh(state: WheelSimulationState, label: str, targets: list[str]):
    if state.session is None or not targets:
        return
    folder = state.run_dir / "captures" / label
    folder.mkdir(parents=True, exist_ok=True)
    await capture_target(state.session, targets, folder)


class WheelComponentModellingAgent:
    agent_id = "19a-wheel-component"

    def __init__(self, state: WheelSimulationState):
        self._state = state

    def supports(self, task: TaskSpec) -> bool:
        return task.kind == "component" and task.component in ("tyre", "rim", "hub")

    async def execute(self, task: TaskSpec, context: AgentExecutionContext) -> AgentExecutionResult:
        validate_planned_specifications([task])
        outcome = await hierarchical_planning.run_component_task(
            self._state.run_dir,
            task,
            self._state.parts,
            self._state.inventory,
            self._state.session,
            self._state.scene_id,
            paid=self._state.paid,
            approve=self._state.approve,
            preflight=None,
            request_limits=None,
            report=self._state.modelling_report_stub(),
        )
        if outcome.get("status") == "success" and task.component in ("tyre", "rim", "hub"):
            part = self._state.parts.get(task.component)
            if part is not None and getattr(part, "target", None):
                await _capture_blender_mesh(self._state, task.component, [part.target])
        return _result_from_modelling_outcome(task.task_id, self.agent_id, outcome)


class WheelAssemblyVerificationAgent:
    agent_id = "19a-wheel-assembly"

    def __init__(self, state: WheelSimulationState):
        self._state = state

    def supports(self, task: TaskSpec) -> bool:
        return task.kind == "verification" and task.component == "assembly"

    async def execute(self, task: TaskSpec, context: AgentExecutionContext) -> AgentExecutionResult:
        validate_planned_specifications([task])
        outcome = await hierarchical_planning.run_assembly_verification(
            self._state.run_dir,
            self._state.parts,
            self._state.inventory,
            self._state.session,
            self._state.inventory_mode,
        )
        if outcome.get("status") == "success":
            tyre = self._state.parts.get("tyre")
            rim = self._state.parts.get("rim")
            if tyre is not None and rim is not None:
                await _capture_blender_mesh(
                    self._state,
                    "assembly",
                    [tyre.target, rim.target],
                )
        return _result_from_modelling_outcome(
            task.task_id,
            self.agent_id,
            outcome,
            extra={
                "assembly_passed": outcome.get("assembly_passed"),
                "measurement_source": outcome.get("measurement_source"),
            },
        )


class WheelBrakeDiscModellingAgent:
    agent_id = "19a-wheel-brake-discs"

    def __init__(self, state: WheelSimulationState):
        self._state = state

    def supports(self, task: TaskSpec) -> bool:
        return task.kind == "component" and task.component == "brake_discs"

    async def execute(self, task: TaskSpec, context: AgentExecutionContext) -> AgentExecutionResult:
        validate_planned_specifications([task])
        outcome = await hierarchical_planning.run_brake_discs(
            self._state.run_dir,
            task,
            self._state.parts,
            self._state.inventory,
            self._state.session,
            self._state.scene_id,
            self._state.inventory_mode,
            paid=self._state.paid,
            approve=self._state.approve,
            preflight=None,
            request_limits=None,
            report=self._state.modelling_report_stub(),
        )
        if outcome.get("status") == "success":
            for side in ("left", "right"):
                key = f"brake_disc_{side}"
                part = self._state.parts.get(key)
                if part is not None and getattr(part, "target", None):
                    await _capture_blender_mesh(self._state, key, [part.target])
        return _result_from_modelling_outcome(
            task.task_id,
            self.agent_id,
            outcome,
            extra={
                "disc_count": outcome.get("disc_count"),
                "targets": outcome.get("targets"),
            },
        )


def build_wheel_simulation_agents(state: WheelSimulationState) -> list:
    return [
        WheelComponentModellingAgent(state),
        WheelAssemblyVerificationAgent(state),
        WheelBrakeDiscModellingAgent(state),
    ]


def _result_from_modelling_outcome(
    task_id: str,
    agent_id: str,
    outcome: dict[str, Any],
    *,
    extra: dict[str, Any] | None = None,
) -> AgentExecutionResult:
    status = outcome.get("status", "failed")
    if status not in ("success", "failed"):
        status = "failed"
    outputs: dict[str, Any] = {
        "verification": dict(outcome.get("verification") or {}),
    }
    if outcome.get("component_report") is not None:
        outputs["component_report"] = outcome["component_report"]
    if extra:
        outputs.update(extra)
    return AgentExecutionResult(
        task_id=task_id,
        status=status,
        agent_id=agent_id,
        reason=outcome.get("reason"),
        outputs=outputs,
    )


async def run_coordinated_wheel_simulation(
    run_dir: Path,
    *,
    run_id: str,
    tasks: Sequence[TaskSpec] | None = None,
    instruction: str = MOTORCYCLE_FRONT_WHEEL,
) -> tuple[Any, WheelSimulationState]:
    """Execute the motorcycle wheel plan through the coordinator in simulation mode."""
    run_dir.mkdir(parents=True, exist_ok=True)
    plan_tasks = list(tasks or motorcycle_front_wheel_plan(instruction))
    validate_planned_specifications(plan_tasks)
    state = WheelSimulationState(run_dir=run_dir)
    report = await run_coordinated_tasks(
        run_id=run_id,
        tasks=plan_tasks,
        agents=build_wheel_simulation_agents(state),
    )
    return report, state