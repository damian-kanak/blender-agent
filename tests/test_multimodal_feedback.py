import asyncio
import json
import struct
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from blender_agent.agents import live_wheel, modeller, multimodal_feedback, multimodal_review, supervised
from blender_agent.agents.assembly import RIM_INSTRUCTION
from blender_agent.agents.reviewer import ReviewReport
from blender_agent.agents.visual_reviewer import VisualReport, visual_review_prompt
from blender_agent.blender.orchestration import INSTRUCTION
from blender_agent.blender.experimental_tyre import TyreScene
from blender_agent.budget.ledger import SpendingLedger
from blender_agent.llm.gateway import ModelResponse

VALID_CONFIG = {
    "OPENAI_API_KEY": "fixture",
    "OPENAI_MODEL": "gpt-6-luna",
    "OPENAI_BUDGET_USD": "1",
    "OPENAI_INPUT_RATE": "0.10",
    "OPENAI_OUTPUT_RATE": "0.50",
}
REQUEST_COST = Decimal("0.000020")


def run(tmp_path, approve=lambda _: True, **options):
    path = tmp_path / "wheel"
    report = asyncio.run(multimodal_feedback.run_multimodal_assembly(
        path, approve=approve, **options,
    ))
    assert json.loads((path / "report.json").read_text()) == json.loads(json.dumps(report))
    return report


def fake_paid(tmp_path, monkeypatch, text='{"diameter_m":0.6,"width_m":0.12}'):
    path = tmp_path / "shared.db"
    monkeypatch.setattr(modeller, "LEDGER_PATH", path)
    monkeypatch.setattr(modeller, "load_config", lambda: VALID_CONFIG)
    monkeypatch.setattr(multimodal_feedback, "LEDGER_PATH", path)
    monkeypatch.setattr(multimodal_feedback, "load_config", lambda: VALID_CONFIG)
    monkeypatch.setattr(live_wheel, "LEDGER_PATH", path)
    monkeypatch.setattr(live_wheel, "load_config", lambda: VALID_CONFIG)
    provider = SimpleNamespace(generate=AsyncMock(side_effect=lambda prompt, max_output_tokens: ModelResponse(
        '{"diameter_m":0.36,"width_m":0.09}' if "rim" in prompt.lower() else text,
        100, 20,
    )))
    monkeypatch.setattr(modeller, "OpenAIProvider", lambda **kwargs: provider)
    return provider, SpendingLedger(path)


def png_header(width=1024, height=1024):
    return (b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"
            + struct.pack(">II", width, height) + b"\x00" * 100)


def test_combine_keeps_visual_separate_from_geometry():
    inventory = ReviewReport(
        "needs_visual_review", True, "not_assessed",
        ("Inventory matches the expected single mesh addition.",), ("Check shape",),
    )
    geometry = {"spec_matches": False}
    visual = VisualReport("issues_detected", ("Tyre looks small.",), ("Measure diameter",))
    combined = multimodal_review.combine_findings(
        inventory, geometry, visual, visual_assessment_mode="geometry_simulation",
    )
    assert combined["geometry_verified"] is False
    assert combined["visual_verdict"] == "issues_detected"
    assert combined["visual_assessment_mode"] == "geometry_simulation"
    assert any(line.startswith("Visual:") for line in combined["combined_findings"])


@pytest.mark.parametrize("spec_matches,verdict", [(False, "issues_detected"), (True, "uncertain")])
def test_simulated_visual_follows_geometry_not_pixels(spec_matches, verdict):
    visual = multimodal_review.simulated_visual_from_geometry({"spec_matches": spec_matches})
    assert visual.verdict == verdict


def test_visual_prompt_includes_component_instruction():
    prompt = visual_review_prompt(INSTRUCTION, "TARGET", {"added": ["tyre"]})
    payload = json.loads(prompt.rsplit("\n", 1)[-1])
    assert payload["instruction"] == INSTRUCTION
    prompt = visual_review_prompt(RIM_INSTRUCTION, "TARGET", {"added": ["rim"]})
    payload = json.loads(prompt.rsplit("\n", 1)[-1])
    assert payload["instruction"] == RIM_INSTRUCTION


def test_offline_multimodal_does_not_touch_production_ledger(tmp_path, monkeypatch):
    prod = tmp_path / "production.db"
    monkeypatch.setattr(multimodal_feedback, "LEDGER_PATH", prod)
    gateway = Mock(side_effect=AssertionError)
    monkeypatch.setattr(supervised, "configured_gateway", gateway)
    report = run(tmp_path)
    gateway.assert_not_called()
    assert report["status"] == "success"
    assert not prod.exists() or SpendingLedger(prod).totals()["spent"] == 0


def test_default_offline_multimodal_assembly(tmp_path, monkeypatch):
    gateway = Mock(side_effect=AssertionError)
    monkeypatch.setattr(supervised, "configured_gateway", gateway)
    report = run(tmp_path)
    gateway.assert_not_called()
    assert report["status"] == "success"
    assert report["multimodal"] is True
    assert report["paid_responses"] == 0
    assert report["vision_responses"] == 0
    assert Decimal(report["text_settled_cost_usd"]) == 0
    assert Decimal(report["vision_settled_cost_usd"]) == 0
    assert report["visual_status"] == "simulated"
    tyre = report["components"]["tyre"]
    first, second = tyre["attempts"]
    assert first["multimodal_review"]["combined"]["visual_status"] == "simulated"
    assert first["multimodal_review"]["visual_assessment_mode"] == "geometry_simulation"
    assert first["multimodal_review"]["visual_request"] is None
    assert first["multimodal_review"]["combined"]["geometry_verified"] is False
    assert first["multimodal_review"]["combined"]["visual_verdict"] == "issues_detected"
    assert second["multimodal_review"]["combined"]["geometry_verified"] is True
    assert report["assembly"]["passed"] is True
    assert report["corrections"] == {"tyre": 1, "rim": 1}


def test_visual_opinion_does_not_accept_bad_geometry(tmp_path, monkeypatch):
    monkeypatch.setattr(supervised, "simulated_proposal", lambda _: '{"diameter_m":0.50,"width_m":0.12}')
    report = run(tmp_path)
    assert report["status"] == "correction_limit"
    attempt = report["components"]["tyre"]["attempts"][-1]
    assert attempt["multimodal_review"]["combined"]["geometry_verified"] is False


def test_vision_decline_stops_before_provider(tmp_path, monkeypatch):
    reviewer = multimodal_feedback.build_visual_reviewer(live=False)[0]
    session = AsyncMock()
    scene = TyreScene(session)
    scene.apply = AsyncMock()
    scene.inventory = AsyncMock(side_effect=[{}, {}, {scene.target: "MESH"}])
    scene.measure = AsyncMock(return_value={
        "spec_matches": True,
        "center_checks": {axis: {"passed": True, "error_m": 0} for axis in "XYZ"},
        "extent_checks": {axis: {"error_m": 0} for axis in "XYZ"},
    })

    async def capture(session_arg, names, folder):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "angles_0.png"
        path.write_bytes(png_header())
        (folder / "caption.txt").write_text("targeted capture", encoding="utf-8")
        return [path]

    monkeypatch.setattr(supervised, "capture_target", capture)
    approve = Mock(side_effect=[True, False])
    report = asyncio.run(supervised.run_loop(
        tmp_path / "tyre", session=session, component=scene, multimodal=True,
        visual_reviewer=reviewer, approve=approve,
    ))
    assert report["status"] == "declined"
    assert approve.call_count == 2


def test_blender_simulated_vision_never_bills_ledger(tmp_path, monkeypatch):
    prod = tmp_path / "production.db"
    monkeypatch.setattr(multimodal_feedback, "LEDGER_PATH", prod)
    reviewer = multimodal_feedback.build_visual_reviewer(live=False)[0]
    session = AsyncMock()
    scene = TyreScene(session)
    scene.apply = AsyncMock()
    measure_values = [
        {"spec_matches": False,
         "center_checks": {a: {"passed": True, "error_m": 0} for a in "XYZ"},
         "extent_checks": {a: {"error_m": -0.06 if a == "X" else 0} for a in "XYZ"}},
        {"spec_matches": True,
         "center_checks": {a: {"passed": True, "error_m": 0} for a in "XYZ"},
         "extent_checks": {a: {"error_m": 0} for a in "XYZ"}},
    ]

    async def measure():
        return measure_values.pop(0)

    scene.measure = measure
    inventory_states = [{}, {}, {scene.target: "MESH"}, {scene.target: "MESH"}, {scene.target: "MESH"}]

    async def inventory():
        return inventory_states.pop(0)

    scene.inventory = inventory

    async def capture(session_arg, names, folder):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "angles_0.png"
        path.write_bytes(png_header())
        (folder / "caption.txt").write_text("targeted capture", encoding="utf-8")
        return [path]

    monkeypatch.setattr(supervised, "capture_target", capture)
    report = asyncio.run(supervised.run_loop(
        tmp_path / "tyre", session=session, component=scene, instruction=INSTRUCTION,
        multimodal=True, visual_reviewer=reviewer, approve=lambda _: True,
    ))
    assert report["status"] == "success"
    assert report["corrections_applied"] == 1
    visual = report["attempts"][0]["multimodal_review"]
    assert visual["visual_assessment_mode"] == "provider_simulation"
    assert visual["visual_request"]["settled_cost_usd"] == "0.00"
    assert INSTRUCTION in visual_review_prompt(
        INSTRUCTION, scene.target, {"added": ["tyre"]},
    )
    assert not prod.exists() or SpendingLedger(prod).totals()["spent"] == 0


def test_paid_multimodal_corrects_controlled_defect_via_model(tmp_path, monkeypatch):
    provider, ledger = fake_paid(tmp_path, monkeypatch, text="unused")
    provider.generate = AsyncMock(side_effect=[
        ModelResponse('{"diameter_m":0.54,"width_m":0.12}', 100, 20),
        ModelResponse('{"diameter_m":0.60,"width_m":0.12}', 100, 20),
        ModelResponse('{"diameter_m":0.34,"width_m":0.09}', 100, 20),
        ModelResponse('{"diameter_m":0.36,"width_m":0.09}', 100, 20),
    ])
    report = run(tmp_path, paid=True, approve=lambda _: True, ledger_path=tmp_path / "shared.db")
    assert report["status"] == "success"
    assert report["corrections"] == {"tyre": 1, "rim": 1}
    tyre = report["components"]["tyre"]["attempts"]
    assert tyre[0]["model"]["source"] == "model"
    assert tyre[0]["multimodal_review"]["combined"]["geometry_verified"] is False
    assert tyre[1]["multimodal_review"]["combined"]["geometry_verified"] is True
    assert report["paid_responses"] == provider.generate.await_count == 4
    assert Decimal(report["text_settled_cost_usd"]) == REQUEST_COST * 4
    assert Decimal(report["vision_settled_cost_usd"]) == 0
    assert Decimal(report["settled_cost_usd"]) == REQUEST_COST * 4
    assert ledger.totals()["spent"] == REQUEST_COST * 4


def test_paid_decline_preserves_preflight_report(tmp_path, monkeypatch):
    factory = Mock(side_effect=AssertionError)
    monkeypatch.setattr(supervised, "configured_gateway", factory)
    monkeypatch.setattr(multimodal_feedback, "load_config", lambda: VALID_CONFIG)
    ledger_path = tmp_path / "ledger.db"
    monkeypatch.setattr(multimodal_feedback, "LEDGER_PATH", ledger_path)
    report = run(tmp_path, paid=True, approve=lambda _: False)
    assert report["status"] == "declined"
    assert report["reason"] == "estimate_declined"
    assert report["text_pricing_preflight"]["pricing_verified"] is True
    assert "experiment_estimate" in report
    factory.assert_not_called()


def test_preflight_failure_writes_report(tmp_path, monkeypatch):
    monkeypatch.setattr(multimodal_feedback, "load_config",
                        lambda: {**VALID_CONFIG, "OPENAI_INPUT_RATE": "0"})
    report = run(tmp_path, paid=True, approve=lambda _: True)
    assert report["status"] == "failed"
    assert report["stage"] == "preflight"
    assert (tmp_path / "wheel" / "report.json").is_file()


def test_vision_request_totals_track_settled_requests():
    components = {
        "tyre": {"attempts": [{
            "multimodal_review": {
                "visual_request": {
                    "settled_cost_usd": "0.0018",
                    "input_tokens": 1800,
                    "output_tokens": 100,
                },
            },
        }]},
    }
    responses, cost, input_tokens, output_tokens = multimodal_feedback.vision_request_totals(
        components,
    )
    assert responses == 1
    assert cost == Decimal("0.0018")
    assert input_tokens == 1800
    assert output_tokens == 100


def test_reviewer_init_failure_writes_report(tmp_path, monkeypatch):
    def boom(**kwargs):
        if kwargs.get("live"):
            raise ValueError("missing vision credentials")
        return multimodal_feedback.SimulatedVisualReviewer(), None, None

    monkeypatch.setattr(multimodal_feedback, "build_visual_reviewer", boom)
    path = tmp_path / "wheel"
    report = asyncio.run(multimodal_feedback.run_multimodal_assembly(
        path, session=object(), live_vision=True, approve=lambda _: True,
    ))
    assert json.loads((path / "report.json").read_text())["stage"] == "reviewer_init"
    assert report["status"] == "failed"
    assert report["stage"] == "reviewer_init"


def test_limited_live_estimate_caps_requests(tmp_path, monkeypatch):
    monkeypatch.setattr(multimodal_feedback, "load_config", lambda: VALID_CONFIG)
    estimate = multimodal_feedback.limited_live_experiment_estimate(
        lambda: multimodal_feedback.pricing_preflight(
            lambda: VALID_CONFIG, tmp_path / "ledger.db",
        ),
    )
    assert estimate["limited_live"] is True
    assert estimate["max_text_requests"] == 4
    assert estimate["max_vision_requests"] == 4
    assert len(estimate["text_requests"]) == 4
    assert len(estimate["vision_requests"]) == 4
    assert estimate["approved_spending_allowance_usd"] == estimate["estimated_maximum_cost_usd"]


def test_bounded_multimodal_estimate_splits_text_and_vision(tmp_path, monkeypatch):
    monkeypatch.setattr(multimodal_feedback, "load_config", lambda: VALID_CONFIG)
    estimate = multimodal_feedback.bounded_multimodal_estimate(
        lambda: multimodal_feedback.pricing_preflight(
            lambda: VALID_CONFIG, tmp_path / "ledger.db",
        ),
        paid=True,
        blender=True,
        live_vision=True,
    )
    assert estimate["max_text_requests"] == 6
    assert estimate["max_vision_requests"] == 6
    assert Decimal(estimate["estimated_text_maximum_cost_usd"]) > 0
    assert Decimal(estimate["estimated_vision_maximum_cost_usd"]) > 0
    assert (
        Decimal(estimate["estimated_maximum_cost_usd"])
        == Decimal(estimate["estimated_text_maximum_cost_usd"])
        + Decimal(estimate["estimated_vision_maximum_cost_usd"])
    )