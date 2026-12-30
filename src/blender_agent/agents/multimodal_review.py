"""Multimodal inventory, geometry and visual findings for Experiment 18."""
from dataclasses import asdict
from decimal import Decimal
import json

from blender_agent.agents.reviewer import MockReviewProvider, ReviewerAgent, ReviewRequest
from blender_agent.agents.visual_reviewer import VisualReport, prepare_review
from blender_agent.llm.vision import MODEL, estimate


def simulated_visual_from_geometry(geometry):
    """Offline visual opinion derived from inspector results, not pixels."""
    if geometry.get("spec_matches"):
        return VisualReport(
            "uncertain",
            ("Simulation: geometry passed; no image interpretation was performed.",),
            ("Inspect the four-view angle sheet manually.",),
        )
    return VisualReport(
        "issues_detected",
        ("Simulation: controlled undersized proposal remains outside specification.",),
        ("Re-measure outside diameter and width before approval.",),
    )


def visual_status_for_mode(visual_assessment_mode):
    if visual_assessment_mode == "live_model":
        return "assessed"
    if visual_assessment_mode in ("geometry_simulation", "provider_simulation"):
        return "simulated"
    return "not_assessed"


def aggregate_visual_status(components):
    modes = []
    for component in (components or {}).values():
        for attempt in component.get("attempts", []):
            modes.append(
                (attempt.get("multimodal_review") or {}).get(
                    "visual_assessment_mode", "not_assessed",
                )
            )
    if any(mode == "live_model" for mode in modes):
        return "assessed"
    if any(mode in ("geometry_simulation", "provider_simulation") for mode in modes):
        return "simulated"
    return "not_assessed"


def combine_findings(inventory, geometry, visual, *, visual_assessment_mode="not_assessed"):
    visual_findings = list(visual.findings) if visual is not None else []
    visual_checks = list(visual.requested_checks) if visual is not None else []
    combined = []
    for item in inventory.findings:
        combined.append(f"Inventory: {item}")
    for item in visual_findings:
        combined.append(f"Visual: {item}")
    if not combined:
        combined.append("Inventory and visual checks recorded.")
    return {
        "geometry_verified": bool(geometry.get("spec_matches")),
        "inventory_passed": inventory.inventory_passed,
        "visual_verdict": visual.verdict if visual is not None else "not_assessed",
        "visual_status": visual_status_for_mode(visual_assessment_mode),
        "visual_assessment_mode": visual_assessment_mode,
        "inventory_findings": list(inventory.findings),
        "visual_findings": visual_findings,
        "requested_checks": sorted(
            set(inventory.requested_checks) | set(visual_checks)
        ),
        "combined_findings": combined,
    }


async def multimodal_review(scene, folder, geometry, instruction, *,
                            visual_reviewer=None, approve_vision=lambda _: False,
                            request_limits=None):
    visual_request = None
    if scene.session is not None:
        inventory = await ReviewerAgent(MockReviewProvider()).review_run(
            folder, scene.target, instruction,
        )
        visual = None
        visual_mode = "not_assessed"
        if visual_reviewer is not None and (folder / "caption.txt").is_file():
            prompt, image = await prepare_review(folder, scene.target, instruction)
            plan = estimate(prompt)
            question = (
                f"Remaining shared ledger budget applies. Vision estimate ${plan.reserved_usd} "
                f"for model {MODEL} ({plan.image_tokens} image allowance tokens, "
                f"{plan.max_output_tokens} max output). Authorize one visual review?"
            )
            if request_limits is not None:
                request_limits.before_vision(Decimal(plan.reserved_usd))
            if not approve_vision(question):
                from blender_agent.agents.supervised import Declined
                raise Declined
            visual, visual_request = await visual_reviewer.review(prompt, image)
            if request_limits is not None:
                request_limits.after_vision(Decimal(visual_request["settled_cost_usd"]))
            visual_mode = visual_request["assessment_mode"]
    else:
        delta = json.loads((folder / "delta.json").read_text())
        after = json.loads((folder / "after.json").read_text())
        request = ReviewRequest(
            instruction, scene.target, delta, after.get(scene.target), (),
        )
        inventory = await MockReviewProvider().review(request)
        visual = simulated_visual_from_geometry(geometry)
        visual_mode = "geometry_simulation"
    combined = combine_findings(
        inventory, geometry, visual, visual_assessment_mode=visual_mode,
    )
    return {
        "inventory": asdict(inventory),
        "visual": asdict(visual) if visual is not None else None,
        "visual_assessment_mode": visual_mode,
        "visual_request": visual_request,
        "combined": combined,
    }