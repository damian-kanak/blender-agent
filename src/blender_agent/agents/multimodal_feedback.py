"""Experiment 18 orchestration for multimodal wheel assembly."""
from decimal import Decimal
from pathlib import Path
import json
import time

from blender_agent.agents.assembly import assemble
from blender_agent.agents.live_wheel import pricing_preflight
from blender_agent.agents.supervised import Declined, MAX_CORRECTIONS
from blender_agent.agents.visual_reviewer import VisualReviewer
from blender_agent.blender.orchestration import write_json
from blender_agent.budget.pricing import BudgetExceeded
from blender_agent.config import LEDGER_PATH, load_config
from blender_agent.llm.vision import MODEL, VisionGateway, VisionResponse


class SimulatedVisionProvider:
    model = MODEL

    async def generate(self, prompt, image, max_output_tokens):
        return VisionResponse(
            text=json.dumps({
                "verdict": "uncertain",
                "findings": ["Simulation: no visual interpretation was performed."],
                "requested_checks": ["Inspect the angle sheet manually."],
            }),
            input_tokens=1800,
            output_tokens=100,
        )


def build_visual_reviewer(*, live=False, ledger_path=LEDGER_PATH):
    from blender_agent.budget.ledger import SpendingLedger
    config = load_config()
    limit = Decimal(config["OPENAI_BUDGET_USD"]) * Decimal("0.90")
    ledger = SpendingLedger(ledger_path)
    if live:
        from blender_agent.llm.vision_provider import OpenAIVisionProvider
        provider = OpenAIVisionProvider(config["OPENAI_API_KEY"])
    else:
        provider = SimulatedVisionProvider()
    return VisualReviewer(VisionGateway(provider, ledger, limit)), ledger, limit


async def run_multimodal_assembly(run_dir: Path, *, session=None, scene_id=None, paid=False,
                                  live_vision=False, approve=lambda _: False,
                                  preflight=pricing_preflight,
                                  approve_vision=None, ledger_path=LEDGER_PATH):
    started = time.perf_counter()
    if approve_vision is None:
        approve_vision = approve
    visual_reviewer = None
    vision_ledger = None
    vision_spent_before = Decimal("0")
    if session is not None or live_vision:
        visual_reviewer, vision_ledger, _ = build_visual_reviewer(
            live=live_vision, ledger_path=ledger_path,
        )
        vision_spent_before = vision_ledger.totals()["spent"]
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
        "vision_cost_usd": "0.00",
        "input_tokens": 0,
        "output_tokens": 0,
        "visual_status": "not_assessed",
    }
    try:
        if paid:
            report["text_pricing_preflight"] = pricing_preflight(
                config_loader=load_config, ledger_path=ledger_path,
            )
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
        report["settled_cost_usd"] = component_report.get("settled_cost_usd", "0.00")
        report["input_tokens"] = component_report.get("input_tokens", 0)
        report["output_tokens"] = component_report.get("output_tokens", 0)
        report["modelling_seconds"] = component_report.get("modelling_seconds", 0)
        report["corrections"] = component_report.get("corrections", {})
        if "pricing_preflight" in component_report:
            report["pricing_preflight"] = component_report["pricing_preflight"]
        if vision_ledger is not None:
            vision_spent = vision_ledger.totals()["spent"] - vision_spent_before
            report["vision_cost_usd"] = str(vision_spent)
            report["vision_responses"] = sum(
                1 for component in report["components"].values()
                for attempt in component.get("attempts", [])
                if attempt.get("multimodal_review", {}).get("visual")
            )
        report["status"] = component_report["status"]
        report["stage"] = component_report.get("stage", "complete")
        report["reason"] = component_report.get("reason", "multimodal_assembly_complete")
        if component_report.get("assembly", {}).get("passed"):
            report["visual_status"] = "assessed"
    except Declined:
        report.update(status="declined", reason="approval_declined")
    except BudgetExceeded:
        report.update(status="budget_exhausted", reason="shared_budget_denied")
    except Exception as error:
        report["reason"] = str(error)
    finally:
        report["elapsed_seconds"] = time.perf_counter() - started
        path = run_dir / "report.json"
        path.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return report