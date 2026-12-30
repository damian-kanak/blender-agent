"""Experiment 19A: hierarchical planning and sequential task execution."""
from decimal import Decimal
from pathlib import Path
import time
from blender_agent.agents.assembly import RIM_INSTRUCTION
from blender_agent.agents.supervised import run_loop
from blender_agent.blender.front_wheel import (
    BRAKE_DISCS_INSTRUCTION,
    BrakeDiscScene,
    HUB_INSTRUCTION,
    HubScene,
)
from blender_agent.blender.observation import capture_target
from blender_agent.blender.orchestration import INSTRUCTION, write_json
from blender_agent.blender.wheel import RimScene, WheelPart, assembly_points, verify_fit
from blender_agent.planning.planner_agent import PlannerAgent
from blender_agent.planning.providers import MOTORCYCLE_FRONT_WHEEL
from blender_agent.planning.specifications import bind_brake_disc_scene, bind_specification_to_scene
from blender_agent.planning.task_graph import PlanningError, TaskSpec

MINIMAL_PNG = b"\x89PNG\r\n\x1a\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xdb\x00\x00\x00\x00IEND\xaeB`\x82"


def write_simulation_preview(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file():
        path.write_bytes(MINIMAL_PNG)


async def run_hierarchical_plan(
    run_dir: Path,
    *,
    instruction=MOTORCYCLE_FRONT_WHEEL,
    session=None,
    scene_id=None,
    paid=False,
    paid_planning=False,
    planning_provider=None,
    approve=lambda question: False,
    preflight=None,
    request_limits=None,
):
    started = time.perf_counter()
    run_dir.mkdir(parents=True, exist_ok=False)
    planner = PlannerAgent(
        paid=paid_planning, approve=approve, provider=planning_provider,
    )
    try:
        plan_doc, ordered = await planner.plan(instruction)
    except PlanningError as error:
        report = {
            "run_id": run_dir.name,
            "experiment": "19a-hierarchical-planning",
            "instruction": instruction,
            "status": "failed",
            "stage": "planning",
            "reason": str(error),
        }
        report.update(planner.usage_summary())
        report["modelling_paid_responses"] = 0
        report["modelling_settled_cost_usd"] = "0.00"
        report["paid_responses"] = report.get("planning_paid_responses", 0)
        report["settled_cost_usd"] = report.get("planning_settled_cost_usd", "0.00")
        report["text_settled_cost_usd"] = report["settled_cost_usd"]
        write_json(run_dir / "report.json", report)
        return report
    inventory = {}
    inventory_mode = "simulated_registry" if session is None else "blender_snapshot"
    parts: dict[str, WheelPart] = {}
    task_states: dict[str, dict] = {}
    report = {
        "run_id": run_dir.name,
        "experiment": "19a-hierarchical-planning",
        "scene_mode": "simulation" if session is None else "blender",
        "model_mode": "paid" if paid else "simulation",
        "planning_mode": "paid" if paid_planning else "simulation",
        "instruction": instruction,
        "plan": plan_doc,
        "status": "failed",
        "stage": "planning",
        "tasks": task_states,
        "components": {},
        "assembly": None,
        "visual_status": "not_assessed",
        "inventory_tracking": inventory_mode,
    }
    report.update(planner.usage_summary())
    try:
        if session is not None and type(scene_id) is not int:
            raise ValueError("An isolated Blender scene ID is required")
        failed = False
        for task in ordered:
            task_states[task.task_id] = {"task": asdict_task(task), "status": "pending"}
            blocked = [
                dep for dep in task.dependencies
                if task_states.get(dep, {}).get("status") != "success"
            ]
            if blocked:
                task_states[task.task_id].update(
                    status="skipped",
                    reason="prerequisite_failed",
                    detail={"blocked_by": blocked},
                )
                continue
            report["stage"] = task.task_id
            if task.kind == "verification" and task.component == "assembly":
                outcome = await run_assembly_verification(
                    run_dir, parts, inventory, session, inventory_mode,
                )
                if outcome.get("assembly_passed") is not None:
                    report["assembly"] = {"passed": outcome["assembly_passed"]}
            elif task.component == "brake_discs":
                outcome = await run_brake_discs(
                    run_dir, task, parts, inventory, session, scene_id, inventory_mode,
                    paid=paid, approve=approve, preflight=preflight,
                    request_limits=request_limits, report=report,
                )
            elif task.kind == "component" and task.component in ("tyre", "rim", "hub"):
                outcome = await run_component_task(
                    run_dir, task, parts, inventory, session, scene_id,
                    paid=paid, approve=approve, preflight=preflight,
                    request_limits=request_limits, report=report,
                )
            else:
                raise ValueError(f"Unsupported task {task.task_id}")
            task_states[task.task_id].update(outcome)
            if outcome["status"] != "success":
                failed = True
                report.update(status="failed", reason=outcome.get("reason", task.task_id))
        if not failed:
            report.update(status="success", stage="complete", reason="hierarchical_plan_complete")
    except Exception as error:
        report["reason"] = str(error)
    finally:
        components = report["components"].values()
        modelling_paid = sum(c.get("paid_responses", 0) for c in components)
        modelling_cost = sum(
            (Decimal(c.get("settled_cost_usd", "0")) for c in components), Decimal("0.00"),
        )
        report["modelling_paid_responses"] = modelling_paid
        report["modelling_settled_cost_usd"] = str(modelling_cost)
        report["paid_responses"] = modelling_paid + report.get("planning_paid_responses", 0)
        total_cost = modelling_cost + Decimal(report.get("planning_settled_cost_usd", "0"))
        report["settled_cost_usd"] = str(total_cost)
        report["text_settled_cost_usd"] = report["settled_cost_usd"]
        report["vision_settled_cost_usd"] = "0"
        report["vision_responses"] = 0
        report["elapsed_seconds"] = time.perf_counter() - started
        report["modelling_seconds"] = sum(c.get("modelling_seconds", 0) for c in components)
        report["corrections"] = {
            kind: component.get("corrections_applied", 0)
            for kind, component in report["components"].items()
        }
        if session is not None and report.get("status") == "success":
            tyre, rim = parts.get("tyre"), parts.get("rim")
            if tyre is not None and rim is not None:
                paths = await capture_target(session, [tyre.target, rim.target], run_dir)
                report["previews"] = [path.name for path in paths]
                report["preview_source"] = "blender_targeted_capture"
        elif session is None and report.get("status") == "success":
            write_simulation_preview(run_dir / "angles_0.png")
            report["preview_source"] = "simulation_placeholder_png"
        write_json(run_dir / "report.json", report)
    return report


def asdict_task(task: TaskSpec) -> dict:
    return {
        "task_id": task.task_id,
        "kind": task.kind,
        "component": task.component,
        "instruction": task.instruction,
        "dependencies": list(task.dependencies),
        "specification": task.specification,
        "verification_criteria": list(task.verification_criteria),
    }


def component_scene(component: str, session, scene_id, inventory):
    mapping = {
        "tyre": (lambda: WheelPart(session, scene_id, inventory, "tyre"), INSTRUCTION),
        "rim": (lambda: RimScene(session, scene_id, inventory, "rim"), RIM_INSTRUCTION),
        "hub": (lambda: HubScene(session, scene_id, inventory, "hub"), HUB_INSTRUCTION),
    }
    factory, instruction = mapping[component]
    return factory(), instruction


def annotate_attempt_observations(attempt, *, session):
    geometry = attempt.get("geometry")
    if isinstance(geometry, dict):
        geometry["measurement_source"] = (
            "analytical_simulation" if session is None else "blender_geometry_inspector"
        )
    if "delta_from_baseline" in attempt:
        attempt["inventory_observation"] = {
            "source": "simulated_registry" if session is None else "blender_snapshot",
            "delta_from_baseline": attempt["delta_from_baseline"],
            "note": "Inventory deltas do not prove mesh geometry; see geometry measurements.",
        }


async def run_component_task(
    run_dir, task, parts, inventory, session, scene_id, *,
    paid, approve, preflight, request_limits, report,
):
    scene, _default = component_scene(task.component, session, scene_id, inventory)
    bind_specification_to_scene(task, scene)
    instruction = task.instruction
    parts[task.component] = scene
    expected_baseline = inventory.copy()
    component_report = await run_loop(
        run_dir / task.component,
        component=scene,
        instruction=instruction,
        session=session,
        paid=paid,
        approve=approve,
        expected_baseline=expected_baseline,
        preflight=preflight,
        request_limits=request_limits,
    )
    for attempt in component_report.get("attempts") or []:
        annotate_attempt_observations(attempt, session=session)
        if session is None and attempt.get("geometry", {}).get("spec_matches"):
            rel = run_dir / task.component / f"attempt_{attempt['index']}" / "angles_0.png"
            write_simulation_preview(rel)
            attempt["previews"] = [f"attempt_{attempt['index']}/angles_0.png"]
    status = component_report["status"]
    if status == "success":
        inventory.update(await scene.inventory())
    for attempt in component_report.get("attempts") or []:
        if "previews" in attempt:
            attempt["previews"] = [
                f"{task.component}/{name}" for name in attempt["previews"]
            ]
    report["components"][task.component] = component_report
    return {
        "status": status,
        "reason": component_report.get("reason"),
        "component_report": f"{task.component}/report.json",
        "verification": {
            criterion: status == "success"
            for criterion in task.verification_criteria
        },
    }


async def run_brake_discs(
    run_dir, task, parts, inventory, session, scene_id, inventory_mode, *,
    paid, approve, preflight, request_limits, report,
):
    hub = parts.get("hub")
    if hub is None or hub.target not in inventory:
        return {"status": "failed", "reason": "hub_missing"}
    if task.specification.get("count") != 2:
        return {"status": "failed", "reason": "unsupported_specification"}
    targets = []
    status = "success"
    reason = "brake_discs_mounted"
    for side in ("left", "right"):
        scene = BrakeDiscScene(session, scene_id, inventory, side)
        bind_brake_disc_scene(task, scene, side)
        key = f"brake_disc_{side}"
        parts[key] = scene
        if session is not None:
            inventory.clear()
            inventory.update(await scene.inventory())
        component_report = await run_loop(
            run_dir / key,
            component=scene,
            instruction=task.instruction,
            session=session,
            paid=paid,
            approve=approve,
            expected_baseline=inventory.copy(),
            preflight=preflight,
            request_limits=request_limits,
        )
        for attempt in component_report.get("attempts") or []:
            annotate_attempt_observations(attempt, session=session)
            if session is None and attempt.get("geometry", {}).get("spec_matches"):
                rel = run_dir / key / f"attempt_{attempt['index']}" / "angles_0.png"
                write_simulation_preview(rel)
                attempt["previews"] = [f"attempt_{attempt['index']}/angles_0.png"]
        if component_report["status"] != "success":
            status = component_report["status"]
            reason = component_report.get("reason", f"brake_disc_{side}_failed")
        if component_report["status"] == "success":
            inventory.update(await scene.inventory())
        targets.append(scene.target)
        report["components"][key] = component_report
    summary = {
        "status": status,
        "targets": targets,
        "mounted_on": hub.target,
        "disc_count": len(targets),
        "geometry_measured": status == "success",
    }
    write_json(run_dir / "brake_discs.json", summary)
    return {
        "status": status,
        "reason": reason,
        "disc_count": len(targets),
        "targets": targets,
        "verification": {
            "disc_count": len(targets) == 2,
            "mounted_on_hub": hub.target in inventory,
        },
        "inventory_observation": {
            "source": inventory_mode,
            "geometry_measured": status == "success",
        },
    }


async def run_assembly_verification(run_dir, parts, inventory, session, inventory_mode):
    tyre, rim = parts.get("tyre"), parts.get("rim")
    if tyre is None or rim is None:
        return {"status": "failed", "reason": "wheel_components_missing"}
    expected = {tyre.target: "MESH", rim.target: "MESH"}
    if set(inventory) != set(expected) and not set(expected).issubset(inventory):
        return {"status": "failed", "reason": "inventory_incomplete"}
    samples = await assembly_points((tyre, rim))
    assembly = verify_fit((tyre, rim), samples)
    assembly["measurement_source"] = (
        "analytical_simulation" if session is None else "blender_wheel_samples"
    )
    assembly["inventory_observation"] = {
        "source": inventory_mode,
        "note": "Fit checks use measured wheel samples, not inventory names alone.",
    }
    write_json(run_dir / "assembly.json", assembly)
    status = "success" if assembly.get("passed") else "failed"
    return {
        "status": status,
        "reason": "assembly_verified" if status == "success" else "assembly_out_of_tolerance",
        "assembly_passed": assembly.get("passed"),
        "verification": {"assembly_passed": assembly.get("passed")},
        "measurement_source": assembly["measurement_source"],
    }