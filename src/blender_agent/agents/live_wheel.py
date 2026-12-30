"""Experiment 17. Compare live wheel proposals with the Experiment 16 baseline."""
from decimal import Decimal, InvalidOperation
from pathlib import Path
import time

from blender_agent.agents.assembly import RIM_INSTRUCTION, assemble
from blender_agent.agents.supervised import (
    MAX_CORRECTIONS, MAX_OUTPUT_TOKENS, proposal_prompt,
)
from blender_agent.blender.experimental_tyre import TyreScene
from blender_agent.blender.orchestration import INSTRUCTION, write_json
from blender_agent.blender.wheel import RimScene
from blender_agent.budget.ledger import SpendingLedger
from blender_agent.budget.official_pricing import SOURCE, verify_configured_pricing
from blender_agent.budget.pricing import BudgetExceeded, ModelPricing
from blender_agent.config import LEDGER_PATH, load_config
from blender_agent.llm.token_estimator import TokenEstimator

USABLE_FRACTION = Decimal("0.90")
EXPERIMENT_16_BASELINE = {
    "status": "success",
    "paid_responses": 0,
    "corrections": {"tyre": 1, "rim": 1},
    "proposals": {
        "tyre": [{"diameter_m": 0.54, "width_m": 0.12},
                 {"diameter_m": 0.60, "width_m": 0.12}],
        "rim": [{"diameter_m": 0.34, "width_m": 0.09},
                {"diameter_m": 0.36, "width_m": 0.09}],
    },
}


def _positive_decimal(value, name):
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, AttributeError) as error:
        raise ValueError(f"Invalid {name}") from error
    if not number.is_finite() or number <= 0:
        raise ValueError(f"Invalid {name}")
    return number


def pricing_preflight(config_loader=None, ledger_path=None):
    """Verify model, prices, budget and the shared ledger before a paid request."""
    config = (load_config if config_loader is None else config_loader)()
    ledger_path = LEDGER_PATH if ledger_path is None else ledger_path
    model = (config.get("OPENAI_MODEL") or "").strip()
    if not model:
        raise ValueError("Missing configuration: OPENAI_MODEL")
    if not (config.get("OPENAI_API_KEY") or "").strip():
        raise ValueError("Missing configuration: OPENAI_API_KEY")
    input_rate = _positive_decimal(config.get("OPENAI_INPUT_RATE"), "OPENAI_INPUT_RATE")
    output_rate = _positive_decimal(config.get("OPENAI_OUTPUT_RATE"), "OPENAI_OUTPUT_RATE")
    official = verify_configured_pricing(model, input_rate, output_rate)
    budget = _positive_decimal(config.get("OPENAI_BUDGET_USD"), "OPENAI_BUDGET_USD")
    usable = budget * USABLE_FRACTION
    totals = SpendingLedger(ledger_path).totals()
    spent = totals["spent"]
    reserved = totals["reserved"]
    available = usable - spent - reserved
    snapshot = {
        "model": model,
        "input_rate": str(official.input_rate),
        "output_rate": str(official.output_rate),
        "configured_input_rate": str(input_rate),
        "configured_output_rate": str(output_rate),
        "pricing_source": SOURCE,
        "pricing_verified": True,
        "budget_usd": str(budget),
        "usable_limit_usd": str(usable),
        "ledger_path": str(ledger_path),
        "ledger_spent_usd": str(spent),
        "ledger_reserved_usd": str(reserved),
        "available_usd": str(available),
    }
    if available <= 0:
        raise BudgetExceeded("Shared ledger has no remaining usable budget")
    return snapshot


def proposal_metrics(report):
    components = {}
    for kind, component in (report.get("components") or {}).items():
        attempts = component.get("attempts") or []
        components[kind] = {
            "status": component.get("status"),
            "corrections_applied": component.get("corrections_applied", 0),
            "proposals": [attempt["proposal"] for attempt in attempts if "proposal" in attempt],
            "paid_responses": component.get("paid_responses", 0),
            "input_tokens": component.get("input_tokens", 0),
            "output_tokens": component.get("output_tokens", 0),
            "settled_cost_usd": component.get("settled_cost_usd", "0.00"),
            "modelling_seconds": component.get("modelling_seconds", 0),
            "elapsed_seconds": component.get("elapsed_seconds", 0),
        }
    assembly = report.get("assembly") or {}
    return {
        "status": report.get("status"),
        "reason": report.get("reason"),
        "scene_mode": report.get("scene_mode"),
        "model_mode": report.get("model_mode"),
        "paid_responses": report.get("paid_responses", 0),
        "settled_cost_usd": report.get("settled_cost_usd", "0.00"),
        "input_tokens": report.get("input_tokens", 0),
        "output_tokens": report.get("output_tokens", 0),
        "modelling_seconds": report.get("modelling_seconds", 0),
        "elapsed_seconds": report.get("elapsed_seconds", 0),
        "corrections": report.get("corrections") or {
            kind: values["corrections_applied"] for kind, values in components.items()
        },
        "assembly_passed": assembly.get("passed"),
        "components": components,
    }


def _same_proposal(left, right, tolerance=1e-9):
    if not left or not right or set(left) != set(right):
        return False
    return all(abs(left[key] - right[key]) <= tolerance for key in left)


def _same_proposals(left, right):
    return len(left) == len(right) and all(
        _same_proposal(a, b) for a, b in zip(left, right)
    )


def _proposal_delta(baseline, candidate):
    delta = {}
    for kind in ("tyre", "rim"):
        left = ((baseline.get("components") or {}).get(kind) or {}).get("proposals") or []
        right = ((candidate.get("components") or {}).get(kind) or {}).get("proposals") or []
        delta[kind] = {
            "baseline": left,
            "candidate": right,
            "first_proposal_match": bool(left and right and _same_proposal(left[0], right[0])),
            "accepted_proposal_match": bool(left and right and _same_proposal(left[-1], right[-1])),
        }
    return delta


def compare_metrics(baseline, candidate):
    return {
        "status_match": baseline.get("status") == candidate.get("status"),
        "assembly_match": baseline.get("assembly_passed") == candidate.get("assembly_passed"),
        "correction_delta": {
            kind: (candidate.get("corrections") or {}).get(kind, 0)
            - (baseline.get("corrections") or {}).get(kind, 0)
            for kind in ("tyre", "rim")
        },
        "paid_response_delta": candidate.get("paid_responses", 0) - baseline.get("paid_responses", 0),
        "token_delta": {
            "input": candidate.get("input_tokens", 0) - baseline.get("input_tokens", 0),
            "output": candidate.get("output_tokens", 0) - baseline.get("output_tokens", 0),
        },
        "cost_delta_usd": str(
            Decimal(candidate.get("settled_cost_usd", "0.00"))
            - Decimal(baseline.get("settled_cost_usd", "0.00"))
        ),
        "modelling_seconds_delta": (
            candidate.get("modelling_seconds", 0) - baseline.get("modelling_seconds", 0)
        ),
        "elapsed_seconds_delta": (
            candidate.get("elapsed_seconds", 0) - baseline.get("elapsed_seconds", 0)
        ),
        "proposals": _proposal_delta(baseline, candidate),
    }


CORRECTION_FEEDBACK = {
    "tyre": {"proposal": {"diameter_m": 0.54, "width_m": 0.12}, "tolerance_m": 0.002,
             "extent_error_m": {"X": -0.06, "Y": 0.0, "Z": -0.06}},
    "rim": {"proposal": {"diameter_m": 0.34, "width_m": 0.09}, "tolerance_m": 0.002,
            "extent_error_m": {"X": -0.02, "Y": 0.0, "Z": -0.02}},
}


def bounded_experiment_estimate(preflight=pricing_preflight):
    snapshot = preflight()
    pricing = ModelPricing(Decimal(snapshot["input_rate"]), Decimal(snapshot["output_rate"]))
    estimator = TokenEstimator()
    requests = []
    parts = (
        ("tyre", TyreScene(), INSTRUCTION),
        ("rim", RimScene(None, None, {}, "rim"), RIM_INSTRUCTION),
    )
    for kind, scene, instruction in parts:
        for attempt in range(MAX_CORRECTIONS + 1):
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
    available = Decimal(snapshot["available_usd"])
    estimate = {
        **snapshot,
        "max_requests": len(requests),
        "requests": requests,
        "estimated_maximum_cost_usd": str(total),
        "budget_sufficient": total <= available,
    }
    if total > available:
        raise BudgetExceeded("Estimated maximum experiment cost exceeds remaining usable budget")
    return estimate


def matches_experiment_16_baseline(metrics):
    expected = EXPERIMENT_16_BASELINE
    if metrics.get("status") != expected["status"]:
        return False
    if metrics.get("paid_responses") != expected["paid_responses"]:
        return False
    if metrics.get("corrections") != expected["corrections"]:
        return False
    for kind, proposals in expected["proposals"].items():
        actual = ((metrics.get("components") or {}).get(kind) or {}).get("proposals") or []
        if not _same_proposals(actual, proposals):
            return False
    return metrics.get("assembly_passed") is True


async def run_live_wheel(run_dir: Path, *, session=None, scene_id=None, paid=False,
                         approve=lambda question: False, preflight=pricing_preflight):
    started = time.perf_counter()
    run_dir.mkdir(parents=True, exist_ok=False)
    report = {
        "run_id": run_dir.name,
        "scene_mode": "simulation" if session is None else "blender",
        "model_mode": "paid" if paid else "simulation",
        "status": "failed",
        "stage": "baseline",
        "baseline": None,
        "candidate": None,
        "comparison": None,
        "matches_experiment_16_baseline": False,
        "paid_responses": 0,
        "settled_cost_usd": "0.00",
        "input_tokens": 0,
        "output_tokens": 0,
        "visual_status": "not_assessed",
    }
    try:
        baseline_report = await assemble(run_dir / "baseline")
        baseline = proposal_metrics(baseline_report)
        report["baseline"] = baseline
        report["matches_experiment_16_baseline"] = matches_experiment_16_baseline(baseline)
        if not report["matches_experiment_16_baseline"]:
            report.update(status="failed", reason="deterministic_baseline_mismatch")
            return report

        report["stage"] = "candidate"
        if paid:
            report["stage"] = "estimate"
            estimate = bounded_experiment_estimate(preflight)
            report["experiment_estimate"] = estimate
            print(f"Verified model: {estimate['model']}")
            print(f"Verified pricing: ${estimate['input_rate']} / ${estimate['output_rate']} per 1M tokens")
            print(f"Remaining usable budget: ${estimate['available_usd']}")
            print(f"Estimated maximum experiment cost: ${estimate['estimated_maximum_cost_usd']}")
            if not approve(
                f"Approve estimated maximum cost ${estimate['estimated_maximum_cost_usd']} "
                f"for up to {estimate['max_requests']} paid requests? "
                f"Remaining usable budget ${estimate['available_usd']}."
            ):
                report.update(status="declined", reason="estimate_declined")
                return report
        if paid or session is not None:
            candidate_report = await assemble(
                run_dir / "candidate", session=session, scene_id=scene_id, paid=paid,
                approve=approve, preflight=preflight if paid else None,
            )
        else:
            candidate_report = baseline_report
        candidate = proposal_metrics(candidate_report)
        report["candidate"] = candidate
        report["comparison"] = compare_metrics(baseline, candidate)
        report["paid_responses"] = candidate["paid_responses"]
        report["settled_cost_usd"] = candidate["settled_cost_usd"]
        report["input_tokens"] = candidate["input_tokens"]
        report["output_tokens"] = candidate["output_tokens"]
        report["modelling_seconds"] = candidate["modelling_seconds"]
        report["corrections"] = candidate["corrections"]
        if "pricing_preflight" in candidate_report:
            report["pricing_preflight"] = candidate_report["pricing_preflight"]
        report["candidate_status"] = candidate_report["status"]
        report["candidate_reason"] = candidate_report.get("reason")
        if candidate_report["status"] == "success":
            report.update(status="success", stage="complete", reason="compared_with_baseline")
        else:
            report.update(
                status=candidate_report["status"],
                stage=candidate_report.get("stage", "candidate"),
                reason=candidate_report.get("reason", "candidate_stopped"),
            )
    except BudgetExceeded:
        report.update(status="budget_exhausted", reason="shared_budget_denied")
    except Exception as error:
        report["reason"] = str(error)
    finally:
        report["elapsed_seconds"] = time.perf_counter() - started
        write_json(run_dir / "report.json", report)
    return report
