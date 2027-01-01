"""Experiment 15. A bounded, supervised tyre modelling loop."""
from dataclasses import asdict
from decimal import Decimal
import json
from pathlib import Path
import time

from blender_agent.agents.modeller import configured_gateway
from blender_agent.agents.multimodal_review import multimodal_review
from blender_agent.agents.reviewer import MockReviewProvider, ReviewerAgent, ReviewRequest
from blender_agent.blender.experimental_tyre import TyreScene
from blender_agent.blender.observation import capture_target, scene_delta
from blender_agent.blender.orchestration import INSTRUCTION, write_json
from blender_agent.budget.pricing import BudgetExceeded, ModelPricing
from blender_agent.llm.token_estimator import TokenEstimator

MAX_CORRECTIONS = 2
MAX_OUTPUT_TOKENS = 512


class Declined(Exception):
    pass


def proposal_prompt(instruction, scene, feedback=None):
    dimensions = scene.dimension_type
    prompt = (instruction + " Return only JSON with absolute numeric fields "
              f"diameter_m in {dimensions.diameter_range} and width_m in "
              f"{dimensions.width_range}. No code or markdown.")
    if feedback:
        prompt += "\nCorrect the measured error (actual minus expected): " + json.dumps(feedback)
    return prompt


def quote_paid_request(prompt, preflight, max_output_tokens=MAX_OUTPUT_TOKENS):
    return quote_paid_request_from_snapshot(
        prompt,
        preflight(),
        max_output_tokens=max_output_tokens,
    )


def quote_paid_request_from_snapshot(prompt, snapshot, *, max_output_tokens=MAX_OUTPUT_TOKENS):
    pricing = ModelPricing(Decimal(snapshot["input_rate"]), Decimal(snapshot["output_rate"]))
    estimated_input_tokens = TokenEstimator().estimate(prompt)
    estimated_cost = pricing.calculate(estimated_input_tokens, max_output_tokens)
    available = Decimal(snapshot["available_usd"])
    quote = {
        **snapshot,
        "estimated_input_tokens": estimated_input_tokens,
        "max_output_tokens": max_output_tokens,
        "estimated_cost_usd": str(estimated_cost),
    }
    if estimated_cost > available:
        raise BudgetExceeded("Estimated request cost exceeds remaining usable budget")
    return quote


def apply_verified_pricing(gateway, snapshot):
    verified = ModelPricing(Decimal(snapshot["input_rate"]), Decimal(snapshot["output_rate"]))
    if (gateway.model != snapshot["model"]
            or gateway.pricing.input_rate != verified.input_rate
            or gateway.pricing.output_rate != verified.output_rate):
        raise ValueError("Gateway pricing is inconsistent with verified configuration")
    gateway.pricing = verified
    return gateway


def simulated_proposal(feedback):
    # Deliberate initial error exercises the measured correction path.
    if feedback is None:
        return '{"diameter_m":0.54,"width_m":0.12}'
    previous = feedback["proposal"]
    errors = feedback["extent_error_m"]
    return json.dumps({"diameter_m": previous["diameter_m"] - errors["X"],
                       "width_m": previous["width_m"] - errors["Y"]})


class Planner:
    def __init__(self, paid, approve, preflight=None, request_limits=None):
        self.paid = paid
        self.approve = approve
        self.preflight = preflight
        self.request_limits = request_limits
        self.preflight_report = None
        self.gateway = None
        self.cost = Decimal("0.00")
        self.responses = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.modelling_seconds = 0.0
        self.last_request = None

    async def propose(self, feedback, scene, instruction):
        self.last_request = None
        if not self.paid:
            started = time.perf_counter()
            if feedback is None and scene.initial_proposal is not None:
                text = json.dumps(asdict(scene.initial_proposal))
            else:
                text = simulated_proposal(feedback)
            elapsed = time.perf_counter() - started
            self.modelling_seconds += elapsed
            self.last_request = {
                "source": "simulation", "input_tokens": 0, "output_tokens": 0,
                "settled_cost_usd": "0.00", "modelling_seconds": elapsed,
            }
            return text
        prompt = proposal_prompt(instruction, scene, feedback)
        quote = None
        if self.preflight is not None:
            quote = quote_paid_request(prompt, self.preflight)
            print(f"Remaining usable budget: ${quote['available_usd']}")
            print(f"Estimated request cost: ${quote['estimated_cost_usd']}")
            question = (
                f"Remaining usable budget ${quote['available_usd']}. "
                f"Estimated request cost ${quote['estimated_cost_usd']} "
                f"({quote['estimated_input_tokens']} estimated input tokens, "
                f"{MAX_OUTPUT_TOKENS} max output tokens). "
                "Authorize one billed text request for component parameters?"
            )
        else:
            question = ("Read API configuration and authorize one billed text request "
                        "for component parameters (maximum 512 output tokens)?")
        if not self.approve(question):
            raise Declined
        if quote is not None and self.request_limits is not None:
            self.request_limits.before_text(Decimal(quote["estimated_cost_usd"]))
        started = time.perf_counter()
        if self.preflight is not None:
            self.preflight_report = self.preflight()
        if self.gateway is None:
            self.gateway = configured_gateway()
            if self.preflight_report is not None:
                apply_verified_pricing(self.gateway, self.preflight_report)
        elif self.preflight_report is not None:
            apply_verified_pricing(self.gateway, self.preflight_report)
        response = await self.gateway.generate(
            agent="modeller", prompt=prompt, max_output_tokens=MAX_OUTPUT_TOKENS
        )
        cost = self.gateway.pricing.calculate(response.input_tokens, response.output_tokens)
        elapsed = time.perf_counter() - started
        self.responses += 1
        self.cost += cost
        self.input_tokens += response.input_tokens
        self.output_tokens += response.output_tokens
        self.modelling_seconds += elapsed
        self.last_request = {
            "source": "model", "input_tokens": response.input_tokens,
            "output_tokens": response.output_tokens, "settled_cost_usd": str(cost),
            "modelling_seconds": elapsed,
        }
        if quote is not None:
            self.last_request["estimated_cost_usd"] = quote["estimated_cost_usd"]
            self.last_request["available_usd"] = quote["available_usd"]
        if self.request_limits is not None:
            self.request_limits.after_text(cost)
        return response.text


async def review(scene, folder, after, delta, instruction):
    if scene.session is None:
        request = ReviewRequest(instruction, scene.target, delta, after.get(scene.target), ())
        return await MockReviewProvider().review(request)
    return await ReviewerAgent(MockReviewProvider()).review_run(folder, scene.target, instruction)


async def run_loop(run_dir: Path, *, session=None, paid=False, approve=lambda question: False,
                   component=None, instruction=INSTRUCTION, expected_baseline=None,
                   preflight=None, multimodal=False, visual_reviewer=None,
                   approve_vision=None, request_limits=None):
    """A new run owns one target. No rollback or retry after an uncertain mutation."""
    started = time.perf_counter()
    if approve_vision is None:
        approve_vision = approve
    run_dir.mkdir(parents=True, exist_ok=False)
    scene = component if component is not None else TyreScene(session)
    session = scene.session
    planner = Planner(paid, approve, preflight=preflight, request_limits=request_limits)
    report = {
        "run_id": run_dir.name, "target": scene.target, "instruction": instruction,
        "scene_mode": "blender" if session is not None else "simulation",
        "model_mode": "paid" if paid else "simulation",
        "status": "failed", "stage": "preflight", "attempts": [],
        "max_corrections": MAX_CORRECTIONS, "corrections_applied": 0,
        "visual_status": "not_assessed", "object_may_remain": False,
    }
    try:
        baseline = await scene.inventory()
        if expected_baseline is not None and baseline != expected_baseline:
            raise RuntimeError("Assembly inventory changed before component")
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
            proposal = await planner.propose(feedback, scene, instruction)
            if planner.last_request is not None:
                attempt["model"] = planner.last_request
            report["stage"] = "validate"
            dimensions = scene.dimension_type.parse(proposal)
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
            if multimodal:
                multimodal_result = await multimodal_review(
                    scene, folder, geometry, instruction,
                    visual_reviewer=visual_reviewer if session is not None else None,
                    approve_vision=approve_vision,
                    request_limits=request_limits,
                )
                attempt["multimodal_review"] = multimodal_result
                attempt["review"] = multimodal_result["inventory"]
                report["visual_status"] = multimodal_result["combined"]["visual_status"]
                if not multimodal_result["combined"]["inventory_passed"]:
                    raise RuntimeError("Inventory review rejected")
            else:
                inventory = await review(scene, folder, after, delta, instruction)
                attempt["review"] = asdict(inventory)
                if not inventory.inventory_passed:
                    raise RuntimeError("Inventory review rejected")
            if geometry["spec_matches"]:
                attempt["decision"] = "accept_dimensions"
                reason = "tyre_spec_matches" if component is None else "component_spec_matches"
                report.update(status="success", stage="complete", reason=reason)
                break
            if not all(row["passed"] for row in geometry["center_checks"].values()):
                raise RuntimeError("Centre drift cannot be corrected by scaling")
            if index == MAX_CORRECTIONS:
                attempt["decision"] = "stop"
                report.update(status="correction_limit", reason="dimensions_still_outside_tolerance")
                break
            attempt["decision"] = "correct_dimensions"
            feedback = {"proposal": attempt["proposal"], "tolerance_m": scene.spec.tolerance_m,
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
        report["input_tokens"] = planner.input_tokens
        report["output_tokens"] = planner.output_tokens
        report["modelling_seconds"] = planner.modelling_seconds
        report["elapsed_seconds"] = time.perf_counter() - started
        if planner.preflight_report is not None:
            report["pricing_preflight"] = planner.preflight_report
        if planner.gateway is not None:
            try:
                totals = planner.gateway.ledger.totals()
                report["shared_ledger_usd"] = {k: str(v) for k, v in totals.items()}
            except Exception:
                report["shared_ledger_usd"] = "unavailable"
        write_json(run_dir / "report.json", report)
    return report
