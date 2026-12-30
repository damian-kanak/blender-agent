"""Experiment 18 orchestration for multimodal wheel assembly."""
from decimal import Decimal
from pathlib import Path
import json
import time

from blender_agent.agents.assembly import RIM_INSTRUCTION, assemble
from blender_agent.agents.live_wheel import bounded_experiment_estimate, pricing_preflight
from blender_agent.agents.supervised import Declined, MAX_CORRECTIONS
from blender_agent.agents.visual_reviewer import VisualReviewer, parse_report, visual_review_prompt
from blender_agent.blender.orchestration import INSTRUCTION
from blender_agent.budget.pricing import BudgetExceeded
from blender_agent.config import LEDGER_PATH, load_config
from blender_agent.llm.vision import MODEL, VisionGateway, VisionResponse, estimate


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


def bounded_multimodal_estimate(preflight=pricing_preflight, *,
                                paid=False, blender=False, live_vision=False):
    text_estimate = bounded_experiment_estimate(preflight) if paid else None
    vision_requests = []
    if blender and live_vision:
        parts = (("tyre", INSTRUCTION), ("rim", RIM_INSTRUCTION))
        for kind, instruction in parts:
            for attempt in range(MAX_CORRECTIONS + 1):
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
    text_total = (Decimal(text_estimate["estimated_maximum_cost_usd"])
                  if text_estimate is not None else Decimal("0"))
    vision_total = sum(
        (Decimal(item["reserved_usd"]) for item in vision_requests), Decimal("0"),
    )
    total = text_total + vision_total
    snapshot = text_estimate or preflight()
    available = Decimal(snapshot["available_usd"])
    payload = {
        **snapshot,
        "paid_text": paid,
        "blender": blender,
        "live_vision": live_vision,
        "max_text_requests": text_estimate["max_requests"] if text_estimate else 0,
        "text_requests": text_estimate["requests"] if text_estimate else [],
        "max_vision_requests": len(vision_requests),
        "vision_requests": vision_requests,
        "estimated_text_maximum_cost_usd": str(text_total),
        "estimated_vision_maximum_cost_usd": str(vision_total),
        "estimated_maximum_cost_usd": str(total),
        "budget_sufficient": total <= available,
    }
    if total > available:
        raise BudgetExceeded("Estimated maximum experiment cost exceeds remaining usable budget")
    return payload


async def run_multimodal_assembly(run_dir: Path, *, session=None, scene_id=None, paid=False,
                                  live_vision=False, approve=lambda _: False,
                                  preflight=pricing_preflight,
                                  approve_vision=None, ledger_path=LEDGER_PATH):
    started = time.perf_counter()
    if approve_vision is None:
        approve_vision = approve
    visual_reviewer = None
    if session is not None or live_vision:
        visual_reviewer, _, _ = build_visual_reviewer(
            live=live_vision,
            ledger_path=ledger_path if live_vision else None,
        )
    report = {
        "run_id": run_dir.name,
        "scene_mode": "simulation" if session is None else "blender",
        "model_mode": "paid" if paid else "simulation",
        "vision_mode": "live" if live_vision else "simulation",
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
    try:
        if paid:
            report["text_pricing_preflight"] = preflight(
                config_loader=load_config, ledger_path=ledger_path,
            )
            report["experiment_estimate"] = bounded_multimodal_estimate(
                preflight,
                paid=True,
                blender=session is not None,
                live_vision=live_vision,
            )
            budget = report["experiment_estimate"]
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
        if component_report.get("assembly", {}).get("passed"):
            report["visual_status"] = "assessed"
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
        path = run_dir / "report.json"
        run_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return report