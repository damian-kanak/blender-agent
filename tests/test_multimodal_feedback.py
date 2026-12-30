import asyncio
import json
import struct
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from blender_agent.agents import multimodal_feedback, multimodal_review, supervised
from blender_agent.agents.reviewer import ReviewReport
from blender_agent.agents.visual_reviewer import VisualReport
from blender_agent.budget.ledger import SpendingLedger
from blender_agent.blender.experimental_tyre import TyreScene
from blender_agent.llm.vision import ImageInput


def run(tmp_path, approve=lambda _: True, **options):
    path = tmp_path / "wheel"
    report = asyncio.run(multimodal_feedback.run_multimodal_assembly(
        path, approve=approve, **options,
    ))
    assert json.loads((path / "report.json").read_text()) == json.loads(json.dumps(report))
    return report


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
    combined = multimodal_review.combine_findings(inventory, geometry, visual)
    assert combined["geometry_verified"] is False
    assert combined["visual_verdict"] == "issues_detected"
    assert any(line.startswith("Visual:") for line in combined["combined_findings"])


@pytest.mark.parametrize("spec_matches,verdict", [(False, "issues_detected"), (True, "uncertain")])
def test_simulated_visual_follows_geometry_not_pixels(spec_matches, verdict):
    visual = multimodal_review.simulated_visual_from_geometry({"spec_matches": spec_matches})
    assert visual.verdict == verdict


def test_default_offline_multimodal_assembly(tmp_path, monkeypatch):
    gateway = Mock(side_effect=AssertionError)
    monkeypatch.setattr(supervised, "configured_gateway", gateway)
    report = run(tmp_path)
    gateway.assert_not_called()
    assert report["status"] == "success"
    assert report["multimodal"] is True
    assert report["paid_responses"] == 0
    assert report["vision_responses"] == 0
    assert report["visual_status"] == "assessed"
    tyre = report["components"]["tyre"]
    first, second = tyre["attempts"]
    assert first["multimodal_review"]["combined"]["geometry_verified"] is False
    assert first["multimodal_review"]["combined"]["visual_verdict"] == "issues_detected"
    assert second["multimodal_review"]["combined"]["geometry_verified"] is True
    assert first["review"]["inventory_passed"] is True
    assert report["assembly"]["passed"] is True
    assert report["corrections"] == {"tyre": 1, "rim": 1}


def test_visual_opinion_does_not_accept_bad_geometry(tmp_path, monkeypatch):
    monkeypatch.setattr(supervised, "simulated_proposal", lambda _: '{"diameter_m":0.50,"width_m":0.12}')
    report = run(tmp_path)
    assert report["status"] == "correction_limit"
    attempt = report["components"]["tyre"]["attempts"][-1]
    assert attempt["multimodal_review"]["combined"]["geometry_verified"] is False


def test_vision_decline_stops_before_provider(tmp_path, monkeypatch):
    monkeypatch.setattr(multimodal_feedback, "LEDGER_PATH", tmp_path / "ledger.db")
    reviewer = multimodal_feedback.build_visual_reviewer(live=False, ledger_path=tmp_path / "ledger.db")[0]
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


def test_blender_simulated_vision_settles_offline_cost(tmp_path, monkeypatch):
    monkeypatch.setattr(multimodal_feedback, "LEDGER_PATH", tmp_path / "vision.db")
    reviewer, ledger, _ = multimodal_feedback.build_visual_reviewer(
        live=False, ledger_path=tmp_path / "vision.db",
    )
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
        tmp_path / "tyre", session=session, component=scene, multimodal=True,
        visual_reviewer=reviewer, approve=lambda _: True,
    ))
    assert report["status"] == "success"
    assert report["corrections_applied"] == 1
    assert report["attempts"][0]["multimodal_review"]["visual"]["verdict"] == "uncertain"
    assert ledger.totals()["spent"] == Decimal("0.0018") * 2


def test_paid_mode_records_pricing_preflight_on_decline(tmp_path, monkeypatch):
    factory = Mock(side_effect=AssertionError)
    monkeypatch.setattr(supervised, "configured_gateway", factory)
    monkeypatch.setattr(multimodal_feedback, "load_config", lambda: {
        "OPENAI_API_KEY": "fixture", "OPENAI_MODEL": "gpt-6-luna",
        "OPENAI_BUDGET_USD": "1", "OPENAI_INPUT_RATE": "0.10", "OPENAI_OUTPUT_RATE": "0.50",
    })
    monkeypatch.setattr(multimodal_feedback, "LEDGER_PATH", tmp_path / "ledger.db")
    report = run(tmp_path, paid=True, approve=lambda _: False)
    assert report["status"] == "declined"
    assert report["text_pricing_preflight"]["pricing_verified"] is True
    factory.assert_not_called()