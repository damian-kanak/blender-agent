"""Experiment 18 orchestration for multimodal wheel assembly."""
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
import json
import time

from blender_agent.agents.assembly import RIM_INSTRUCTION, assemble
from blender_agent.agents.live_wheel import (
    CORRECTION_FEEDBACK,
    bounded_experiment_estimate,
    pricing_preflight,
)
from blender_agent.agents.multimodal_review import aggregate_visual_status
from blender_agent.agents.supervised import (
    Declined,
    MAX_CORRECTIONS,
    MAX_OUTPUT_TOKENS,
    proposal_prompt,
)
from blender_agent.agents.visual_reviewer import VisualReviewer, parse_report, visual_review_prompt
from blender_agent.blender.experimental_tyre import TyreScene
from blender_agent.blender.orchestration import INSTRUCTION
from blender_agent.blender.wheel import RimScene
from blender_agent.budget.pricing import BudgetExceeded, ModelPricing
from blender_agent.config import LEDGER_PATH, load_config
from blender_agent.llm.token_estimator import TokenEstimator
from blender_agent.llm.vision import MODEL, VisionGateway, VisionResponse, estimate

LIMITED_LIVE_TEXT_REQUESTS = 4
LIMITED_LIVE_VISION_REQUESTS = 4
LIMITED_LIVE_ATTEMPTS_PER_COMPONENT = 2


@dataclass
class LiveRequestLimits:
    max_text: int
    max_vision: int
    spending_allowance_usd: Decimal
    text_count: int = 0
    vision_count: int = 0
    text_spent: Decimal = field(default_factory=lambda: Decimal("0"))
    vision_spent: Decimal = field(default_factory=lambda: Decimal("0"))

    @property
    def spent_total(self):
        return self.text_spent + self.vision_spent

    def before_text(self, estimated_usd: Decimal):
        if self.text_count >= self.max_text:
            raise BudgetExceeded("Live experiment text request limit reached")
        if self.spent_total + estimated_usd > self.spending_allowance_usd:
            raise BudgetExceeded("Would exceed approved cumulative spending allowance")

    def after_text(self, actual_usd: Decimal):
        self.text_count += 1
        self.text_spent += actual_usd
        self._assert_allowance()

    def before_vision(self, reserved_usd: Decimal):
        if self.vision_count >= self.max_vision:
            raise BudgetExceeded("Live experiment vision request limit reached")
        if self.spent_total + reserved_usd > self.spending_allowance_usd:
            raise BudgetExceeded("Would exceed approved cumulative spending allowance")

    def after_vision(self, actual_usd: Decimal):
        self.vision_count += 1
        self.vision_spent += actual_usd
        self._assert_allowance()

    def _assert_allowance(self):
        if self.spent_total > self.spending_allowance_usd:
            raise BudgetExceeded("Approved cumulative spending allowance exceeded")


class SimulatedVisionProvider:
    model = MODEL

    async def generate(self, prompt, image, max_output_tokens):
        return VisionResponse(
            text=json.dumps({
                "verdict": "uncertain",
                "findings": ["Simulation: no visual interpretation was performed."],
                "requested_checks": ["Inspect the angle sheet manually."],
            }),
            input_tokens=0,
            output_tokens=0,
        )


class SimulatedVisualReviewer:
    """Blender capture path without billing or production ledger writes."""

    async def review(self, prompt: str, image):
        response = await SimulatedVisionProvider().generate(prompt, image, 0)
        return parse_report(response.text), {
            "source": "simulation",
            "model": MODEL,
            "assessment_mode": "provider_simulation",
            "input_tokens": 0,
            "output_tokens": 0,
            "settled_cost_usd": "0.00",
        }


def build_visual_reviewer(*, live=False, ledger_path=None):
    from blender_agent.budget.ledger import SpendingLedger
    if not live:
        return SimulatedVisualReviewer(), None, None
    config = load_config()
    limit = Decimal(config["OPENAI_BUDGET_USD"]) * Decimal("0.90")
    path = LEDGER_PATH if ledger_path is None else ledger_path
    ledger = SpendingLedger(path)
    from blender_agent.llm.vision_provider import OpenAIVisionProvider
    provider = OpenAIVisionProvider(config["OPENAI_API_KEY"])
    return VisualReviewer(VisionGateway(provider, ledger, limit)), ledger, limit


def vision_request_totals(components):
    responses = 0
    cost = Decimal("0.00")
    input_tokens = 0
    output_tokens = 0
    for component in (components or {}).values():
        for attempt in component.get("attempts", []):
            request = (attempt.get("multimodal_review") or {}).get("visual_request")
            if request is None:
                continue
            responses += 1
            cost += Decimal(request.get("settled_cost_usd", "0"))
            input_tokens += request.get("input_tokens", 0)
            output_tokens += request.get("output_tokens", 0)
    return responses, cost, input_tokens, output_tokens


def _text_requests_estimate(preflight, *, limited):
    snapshot = preflight()
    pricing = ModelPricing(Decimal(snapshot["input_rate"]), Decimal(snapshot["output_rate"]))
    estimator = TokenEstimator()
    requests = []
    parts = (
        ("tyre", TyreScene(), INSTRUCTION),
        ("rim", RimScene(None, None, {}, "rim"), RIM_INSTRUCTION),
    )
    attempt_range = (
        range(LIMITED_LIVE_ATTEMPTS_PER_COMPONENT) if limited
        else range(MAX_CORRECTIONS + 1)
    )
    for kind, scene, instruction in parts:
        for attempt in attempt_range:
            feedback = None if attempt == 0 else CORRECTION_FEEDBACK[kind]
            prompt = proposal_prompt(instruction, scene, feedback)
            estimated_input_tokens = estimator.estimate(prompt)
            estimated_cost = pricing.calculate(estimated_input_tokens, MAX_OUTPUT_TOKENS)
            requests.append({
                "component": kind,
                "attempt": attempt,
                "estimated_input_tokens": estimated_input_tokens,
                "max_output_tokens": MAX_OUTPUT_TOKENS,
                "estimated_cost_usd": str(estimated_cost),
            })
    total = sum((Decimal(item["estimated_cost_usd"]) for item in requests), Decimal("0"))
    return snapshot, requests, total


def bounded_multimodal_estimate(preflight=pricing_preflight, *,
                                paid=False, blender=False, live_vision=False,
                                limited=False):
    text_estimate = None
    text_total = Decimal("0")
    text_requests = []
    max_text_requests = 0
    snapshot = None
    if paid:
        if limited:
            snapshot, text_requests, text_total = _text_requests_estimate(
                preflight, limited=True,
            )
            max_text_requests = LIMITED_LIVE_TEXT_REQUESTS
        else:
            text_estimate = bounded_experiment_estimate(preflight)
            text_total = Decimal(text_estimate["estimated_maximum_cost_usd"])
            text_requests = text_estimate["requests"]
            max_text_requests = text_estimate["max_requests"]
            snapshot = text_estimate
    vision_requests = []
    if blender and live_vision:
        attempt_range = (
            range(LIMITED_LIVE_ATTEMPTS_PER_COMPONENT) if limited
            else range(MAX_CORRECTIONS + 1)
        )
        parts = (("tyre", INSTRUCTION), ("rim", RIM_INSTRUCTION))
        for kind, instruction in parts:
            for attempt in attempt_range:
                prompt = visual_review_prompt(
                    instruction, f"Experiment16_{kind}_estimate", {"added": [kind]},
                )
                plan = estimate(prompt)
                vision_requests.append({
                    "component": kind,
                    "attempt": attempt,
                    "model": MODEL,
                    "image_tokens": plan.image_tokens,
                    "max_output_tokens": plan.max_output_tokens,
                    "reserved_usd": str(plan.reserved_usd),
                })
    vision_total = sum(
        (Decimal(item["reserved_usd"]) for item in vision_requests), Decimal("0"),
    )
    total = text_total + vision_total
    if snapshot is None:
        snapshot = preflight()
    available = Decimal(snapshot["available_usd"])
    payload = {
        **snapshot,
        "limited_live": limited,
        "paid_text": paid,
        "blender": blender,
        "live_vision": live_vision,
        "max_text_requests": max_text_requests if paid else 0,
        "text_requests": text_requests,
        "max_vision_requests": (
            LIMITED_LIVE_VISION_REQUESTS if limited and live_vision
            else len(vision_requests)
        ),
        "vision_requests": vision_requests,
        "estimated_text_maximum_cost_usd": str(text_total),
        "estimated_vision_maximum_cost_usd": str(vision_total),
        "estimated_maximum_cost_usd": str(total),
        "approved_spending_allowance_usd": str(total) if limited else None,
        "budget_sufficient": total <= available,
    }
    if total > available:
        raise BudgetExceeded("Estimated maximum experiment cost exceeds remaining usable budget")
    return payload


def limited_live_experiment_estimate(preflight=pricing_preflight):
    return bounded_multimodal_estimate(
        preflight, paid=True, blender=True, live_vision=True, limited=True,
    )


def _write_report(run_dir: Path, report: dict):
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / "report.json"
    path.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")


async def run_multimodal_assembly(run_dir: Path, *, session=None, scene_id=None, paid=False,
                                  live_vision=False, limited_live=False,
                                  approve=lambda _: False,
                                  preflight=pricing_preflight,
                                  approve_vision=None, ledger_path=LEDGER_PATH):
    started = time.perf_counter()
    if approve_vision is None:
        approve_vision = approve
    report = {
        "run_id": run_dir.name,
        "scene_mode": "simulation" if session is None else "blender",
        "model_mode": "paid" if paid else "simulation",
        "vision_mode": "live" if live_vision else "simulation",
        "limited_live": limited_live,
        "multimodal": True,
        "status": "failed",
        "stage": "preflight",
        "max_corrections": MAX_CORRECTIONS,
        "paid_responses": 0,
        "vision_responses": 0,
        "settled_cost_usd": "0.00",
        "text_settled_cost_usd": "0.00",
        "vision_settled_cost_usd": "0.00",
        "vision_cost_usd": "0.00",
        "input_tokens": 0,
        "output_tokens": 0,
        "vision_input_tokens": 0,
        "vision_output_tokens": 0,
        "visual_status": "not_assessed",
    }
    request_limits = None
    visual_reviewer = None
    try:
        if session is not None or live_vision:
            try:
                visual_reviewer, _, _ = build_visual_reviewer(
                    live=live_vision,
                    ledger_path=ledger_path if live_vision else None,
                )
            except Exception as error:
                report.update(
                    status="failed", stage="reviewer_init", reason=str(error),
                )
                return report
        if paid:
            report["text_pricing_preflight"] = preflight(
                config_loader=load_config, ledger_path=ledger_path,
            )
            report["experiment_estimate"] = bounded_multimodal_estimate(
                preflight,
                paid=True,
                blender=session is not None,
                live_vision=live_vision,
                limited=limited_live,
            )
            budget = report["experiment_estimate"]
            if limited_live:
                request_limits = LiveRequestLimits(
                    LIMITED_LIVE_TEXT_REQUESTS,
                    LIMITED_LIVE_VISION_REQUESTS,
                    Decimal(budget["estimated_maximum_cost_usd"]),
                )
                report["approved_spending_allowance_usd"] = budget[
                    "estimated_maximum_cost_usd"
                ]
            question = (
                f"Approve estimated maximum cost ${budget['estimated_maximum_cost_usd']} "
                f"(text ${budget['estimated_text_maximum_cost_usd']}, "
                f"vision ${budget['estimated_vision_maximum_cost_usd']}) "
                f"for up to {budget['max_text_requests']} text and "
                f"{budget['max_vision_requests']} vision requests? "
                f"Remaining usable budget ${budget['available_usd']}."
            )
            if not approve(question):
                report.update(status="declined", reason="estimate_declined", stage="estimate")
                return report
        component_report = await assemble(
            run_dir, session=session, scene_id=scene_id, paid=paid, approve=approve,
            preflight=preflight if paid else None,
            multimodal=True, visual_reviewer=visual_reviewer,
            approve_vision=approve_vision,
            request_limits=request_limits,
        )
        report["components"] = component_report["components"]
        report["assembly"] = component_report.get("assembly")
        report["specifications"] = component_report.get("specifications")
        report["paid_responses"] = component_report.get("paid_responses", 0)
        text_cost = Decimal(component_report.get("settled_cost_usd", "0"))
        report["text_settled_cost_usd"] = str(text_cost)
        report["input_tokens"] = component_report.get("input_tokens", 0)
        report["output_tokens"] = component_report.get("output_tokens", 0)
        report["modelling_seconds"] = component_report.get("modelling_seconds", 0)
        report["corrections"] = component_report.get("corrections", {})
        if "pricing_preflight" in component_report:
            report["pricing_preflight"] = component_report["pricing_preflight"]
        vision_responses, vision_cost, vision_in, vision_out = vision_request_totals(
            report.get("components"),
        )
        report["vision_responses"] = vision_responses
        report["vision_settled_cost_usd"] = str(vision_cost)
        report["vision_cost_usd"] = str(vision_cost)
        report["vision_input_tokens"] = vision_in
        report["vision_output_tokens"] = vision_out
        report["settled_cost_usd"] = str(text_cost + vision_cost)
        report["status"] = component_report["status"]
        report["stage"] = component_report.get("stage", "complete")
        report["reason"] = component_report.get("reason", "multimodal_assembly_complete")
        report["visual_status"] = aggregate_visual_status(report.get("components"))
        if request_limits is not None:
            report["request_limits"] = {
                "text_count": request_limits.text_count,
                "vision_count": request_limits.vision_count,
                "text_spent_usd": str(request_limits.text_spent),
                "vision_spent_usd": str(request_limits.vision_spent),
                "spent_total_usd": str(request_limits.spent_total),
                "spending_allowance_usd": str(request_limits.spending_allowance_usd),
            }
    except Declined:
        report.update(status="declined", reason="approval_declined")
    except BudgetExceeded:
        report.update(status="budget_exhausted", reason="shared_budget_denied")
    except ValueError as error:
        report.update(status="failed", stage="preflight", reason=str(error))
    except Exception as error:
        report["reason"] = str(error)
    finally:
        report["elapsed_seconds"] = time.perf_counter() - started
        _write_report(run_dir, report)
    return report