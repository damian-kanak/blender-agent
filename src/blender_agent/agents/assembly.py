"""Supervise two independently owned components, then inspect their fit together."""
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path

from blender_agent.agents.supervised import run_loop
from blender_agent.blender.observation import capture_target
from blender_agent.blender.orchestration import INSTRUCTION, write_json
from blender_agent.blender.wheel import RimScene, WheelPart, assembly_points, verify_fit

RIM_INSTRUCTION = (
    "Create an upright motorcycle rim with 0.36 m outside diameter, 0.32 m bore, "
    "0.09 m width along Y, centred at (2, 0, 0.30) m. The bore scales with diameter."
)


async def assemble(run_dir: Path, *, session=None, scene_id=None, paid=False,
                   approve=lambda question: False):
    run_dir.mkdir(parents=True, exist_ok=False)
    inventory = {}
    parts = (WheelPart(session, scene_id, inventory, "tyre"),
             RimScene(session, scene_id, inventory, "rim"))
    report = {
        "run_id": run_dir.name, "scene_mode": "simulation" if session is None else "blender",
        "scene_id": scene_id, "model_mode": "paid" if paid else "simulation",
        "stage": "preflight", "status": "failed", "components": {}, "assembly": None,
        "specifications": {p.kind: {**asdict(p.spec), "inner_diameter_m": 2*min(
            radius for radius, _ in p.profile)} for p in parts},
        "visual_status": "not_assessed",
    }
    try:
        if session is not None and type(scene_id) is not int:
            raise ValueError("An isolated Blender scene ID is required")
        expected = {}
        for part, instruction in zip(parts, (INSTRUCTION, RIM_INSTRUCTION)):
            report["stage"] = part.kind
            component = await run_loop(
                run_dir / part.kind, component=part, instruction=instruction,
                paid=paid, approve=approve, expected_baseline=expected,
            )
            report["components"][part.kind] = component
            # Nested reports use paths relative to the assembly directory.
            for attempt in component["attempts"]:
                if "previews" in attempt:
                    attempt["previews"] = [f"{part.kind}/{name}" for name in attempt["previews"]]
            if component["status"] != "success":
                report.update(status=component["status"], reason=component["reason"])
                return report
            expected[part.target] = "MESH"

        report["stage"] = "assembly"
        if await parts[0].inventory() != expected:
            raise RuntimeError("Unexpected final inventory")
        report["assembly"] = verify_fit(parts, await assembly_points(parts))
        if session is not None:
            paths = await capture_target(session, list(expected), run_dir)
            report["previews"] = [p.name for p in paths]
        if report["assembly"]["passed"]:
            report.update(status="success", stage="complete", reason="assembly_verified")
        else:
            report.update(status="rejected", reason="assembly_out_of_tolerance")
    except Exception as error:
        report["reason"] = str(error)
    finally:
        components = report["components"].values()
        report["paid_responses"] = sum(c["paid_responses"] for c in components)
        report["settled_cost_usd"] = str(sum(
            (Decimal(c["settled_cost_usd"]) for c in components), Decimal("0.00")
        ))
        write_json(run_dir / "report.json", report)
    return report
