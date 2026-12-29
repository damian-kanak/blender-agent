"""Experiment 14B: one bounded, offline fixture workflow."""
import json
from dataclasses import asdict
from pathlib import Path

from blender_agent.agents.reviewer import MockReviewProvider, ReviewerAgent
from blender_agent.blender.fixture import create_tyre_fixture
from blender_agent.blender.geometry import inspect_geometry
from blender_agent.blender.observation import capture_target, scene_delta, snapshot

INSTRUCTION = (
    "Add one upright motorcycle tyre mesh, 0.60 m outside diameter, "
    "0.12 m width along Y, centred at (2, 0, 0.30) m."
)


def write_json(path: Path, value):
    with path.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2, allow_nan=False)
        handle.write("\n")


async def run_fixture_workflow(session, run_dir: Path) -> dict:
    """Run one fixture experiment; stop at a failed gate, never retry or delete."""
    run_dir.mkdir(parents=True, exist_ok=False)
    report = {
        "status": "failed",
        "stage": "snapshot_before",
        "completed_steps": [],
        "instruction": INSTRUCTION,
        "target": None,
        "inventory_passed": None,
        "geometry": None,
        "review": None,
        "previews": [],
        "fixture_may_remain": False,
        "llm_calls": 0,
        "api_cost_usd": "0.00",
    }

    def advance(stage):
        report["completed_steps"].append(report["stage"])
        report["stage"] = stage

    try:
        before = await snapshot(session)
        write_json(run_dir / "before.json", before)
        advance("create_fixture")
        # A failed call may still have mutated Blender.
        report["fixture_may_remain"] = True
        target = await create_tyre_fixture(session)
        report["target"] = target
        advance("snapshot_after")
        after = await snapshot(session)
        write_json(run_dir / "after.json", after)
        delta = scene_delta(before, after)
        write_json(run_dir / "delta.json", delta)
        report["inventory_passed"] = (
            delta == {"added": [target], "removed": [], "type_changed": []}
            and after.get(target) == "MESH"
        )
        if not report["inventory_passed"]:
            report.update(status="rejected", stage="inventory",
                          error="Expected exactly one new mesh and no inventory removals or type changes.")
        else:
            advance("geometry")
            geometry = await inspect_geometry(session, target)
            report["geometry"] = geometry
            write_json(run_dir / "geometry.json", geometry)
            if not geometry["spec_matches"]:
                report.update(status="rejected", error="Geometry does not match tyre specification.")
            else:
                advance("capture")
                previews = await capture_target(session, [target], run_dir)
                report["previews"] = [path.name for path in previews]
                advance("review")
                review = await ReviewerAgent(MockReviewProvider()).review_run(
                    run_dir, target, INSTRUCTION
                )
                report["review"] = asdict(review)
                report["status"] = review.verdict
                advance("complete")
    except Exception as error:
        report["error"] = f"{type(error).__name__}: {error}"

    write_json(run_dir / "report.json", report)
    return report
