"""Experiment 15. A bounded, supervised tyre modelling loop."""
from dataclasses import asdict
from decimal import Decimal
import json
from pathlib import Path

from blender_agent.agents.modeller import configured_gateway
from blender_agent.agents.reviewer import MockReviewProvider, ReviewerAgent, ReviewRequest
from blender_agent.blender.experimental_tyre import Dimensions, TyreScene
from blender_agent.blender.geometry import TyreSpec
from blender_agent.blender.observation import capture_target, scene_delta
from blender_agent.blender.orchestration import INSTRUCTION, write_json
from blender_agent.budget.pricing import BudgetExceeded

MAX_CORRECTIONS = 2
PROMPT = INSTRUCTION + (
    ' Return only one JSON object with numeric fields "diameter_m" (0.45 to 0.75) '
    'and "width_m" (0.08 to 0.16). Use absolute dimensions. No code or markdown.'
)


class Declined(Exception):
    pass


def simulated_proposal(feedback):
    # Deliberate initial error exercises the measured correction path.
    if feedback is None:
        return '{"diameter_m":0.54,"width_m":0.12}'
    previous = feedback["proposal"]
    errors = feedback["extent_error_m"]
    return json.dumps({"diameter_m": previous["diameter_m"] - errors["X"],
                       "width_m": previous["width_m"] - errors["Y"]})


class Planner:
    def __init__(self, paid, approve):
        self.paid = paid
        self.approve = approve
        self.gateway = None
        self.cost = Decimal("0.00")
        self.responses = 0

    async def propose(self, feedback):
        if not self.paid:
            return simulated_proposal(feedback)
        prompt = PROMPT
        if feedback:
            prompt += "\nCorrect the measured error (actual minus expected): " + json.dumps(feedback)
        if not self.approve("Read API configuration and authorize one billed text request "
                            "for tyre parameters (maximum 512 output tokens)?"):
            raise Declined
        if self.gateway is None:
            self.gateway = configured_gateway()
        response = await self.gateway.generate(
            agent="modeller", prompt=prompt, max_output_tokens=512
        )
        self.responses += 1
        self.cost += self.gateway.pricing.calculate(response.input_tokens, response.output_tokens)
        return response.text


async def review(scene, folder, after, delta):
    if scene.session is None:
        request = ReviewRequest(INSTRUCTION, scene.target, delta, after.get(scene.target), ())
        return await MockReviewProvider().review(request)
    return await ReviewerAgent(MockReviewProvider()).review_run(folder, scene.target, INSTRUCTION)


async def run_loop(run_dir: Path, *, session=None, paid=False, approve=lambda question: False):
    """A new run owns one target. No rollback or retry after an uncertain mutation."""
    run_dir.mkdir(parents=True, exist_ok=False)
    scene = TyreScene(session)
    planner = Planner(paid, approve)
    report = {
        "run_id": run_dir.name, "target": scene.target, "instruction": INSTRUCTION,
        "scene_mode": "blender" if session is not None else "simulation",
        "model_mode": "paid" if paid else "simulation",
        "status": "failed", "stage": "preflight", "attempts": [],
        "max_corrections": MAX_CORRECTIONS, "corrections_applied": 0,
        "visual_status": "not_assessed", "object_may_remain": False,
    }
    try:
        baseline = await scene.inventory()
        if scene.target in baseline:
            raise RuntimeError("Target already exists")
        expected = {**baseline, scene.target: "MESH"}
        feedback = None
        for index in range(MAX_CORRECTIONS + 1):
            folder = run_dir / f"attempt_{index}"
            folder.mkdir()
            attempt = {"index": index, "action": "correct" if index else "create",
                       "feedback": feedback, "executed": False}
            report["attempts"].append(attempt)
            report["stage"] = "model"
            proposal = await planner.propose(feedback)
            report["stage"] = "validate"
            dimensions = Dimensions.parse(proposal)
            attempt["proposal"] = asdict(dimensions)

            if session is not None:
                report["stage"] = "approval"
                question = (f"{attempt['action']} {scene.target} in Blender with "
                            f"{attempt['proposal']}? Previous review: {feedback}")
                if not approve(question):
                    raise Declined
                if await scene.inventory() != (expected if index else baseline):
                    raise RuntimeError("Inventory changed before execution")
                report["object_may_remain"] = True

            report["stage"] = "execute"
            await scene.apply(dimensions)
            attempt["executed"] = True
            report["corrections_applied"] = index
            report["stage"] = "observe"
            after = await scene.inventory()
            # Recheck the original one-mesh contract on every iteration.
            delta = scene_delta(baseline, after)
            attempt["delta_from_baseline"] = delta
            for filename, data in (("before", baseline), ("after", after), ("delta", delta)):
                write_json(folder / f"{filename}.json", data)
            if after != expected:
                raise RuntimeError("Unexpected inventory after execution")
            if session is not None:
                paths = await capture_target(session, [scene.target], folder)
                attempt["previews"] = [str(p.relative_to(run_dir)) for p in paths]

            report["stage"] = "measure"
            geometry = await scene.measure()
            attempt["geometry"] = geometry
            report["stage"] = "review"
            inventory = await review(scene, folder, after, delta)
            attempt["review"] = asdict(inventory)
            if not inventory.inventory_passed:
                raise RuntimeError("Inventory review rejected")
            if geometry["spec_matches"]:
                attempt["decision"] = "accept_dimensions"
                report.update(status="success", stage="complete", reason="tyre_spec_matches")
                break
            if not all(row["passed"] for row in geometry["center_checks"].values()):
                raise RuntimeError("Centre drift cannot be corrected by scaling")
            if index == MAX_CORRECTIONS:
                attempt["decision"] = "stop"
                report.update(status="correction_limit", reason="dimensions_still_outside_tolerance")
                break
            attempt["decision"] = "correct_dimensions"
            feedback = {"proposal": attempt["proposal"], "tolerance_m": TyreSpec().tolerance_m,
                        "extent_error_m": {axis: row["error_m"]
                                           for axis, row in geometry["extent_checks"].items()}}
    except Declined:
        report.update(status="declined", reason="approval_declined")
    except BudgetExceeded:
        report.update(status="budget_exhausted", reason="shared_budget_denied")
    except Exception as error:
        # Provider errors can include sensitive request details.
        report["reason"] = type(error).__name__ if report["stage"] == "model" else str(error)
    finally:
        report["paid_responses"] = planner.responses
        report["settled_cost_usd"] = str(planner.cost)
        if planner.gateway is not None:
            try:
                totals = planner.gateway.ledger.totals()
                report["shared_ledger_usd"] = {k: str(v) for k, v in totals.items()}
            except Exception:
                report["shared_ledger_usd"] = "unavailable"
        write_json(run_dir / "report.json", report)
    return report
