import asyncio
from contextlib import redirect_stdout
from decimal import Decimal
from io import StringIO
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from blender_agent.agents import modeller, supervised
from blender_agent.blender.experimental_tyre import Dimensions, TyreScene
from blender_agent.budget.ledger import SpendingLedger
from blender_agent.llm.gateway import ModelResponse


def run(tmp_path, **options):
    path = tmp_path / "run"
    report = asyncio.run(supervised.run_loop(path, **options))
    assert json.loads((path / "report.json").read_text()) == json.loads(json.dumps(report))
    return report


def test_offline_feedback_and_report(tmp_path, monkeypatch):
    factory = Mock(side_effect=AssertionError)
    monkeypatch.setattr(supervised, "configured_gateway", factory)
    report = run(tmp_path)
    factory.assert_not_called()
    assert report["status"] == "success"
    assert report["corrections_applied"] == 1
    assert report["paid_responses"] == 0
    assert Decimal(report["settled_cost_usd"]) == 0
    first, second = report["attempts"]
    assert first["decision"] == "correct_dimensions"
    assert second["feedback"]["extent_error_m"]["X"] == pytest.approx(-0.06)
    assert second["geometry"]["spec_matches"]
    assert second["review"]["visual_status"] == "not_assessed"
    for attempt in report["attempts"]:
        assert attempt["delta_from_baseline"]["added"] == [report["target"]]
        assert attempt["geometry"]["target"] == report["target"]
    with pytest.raises(FileExistsError):
        run(tmp_path)


@pytest.mark.parametrize("diameter,status,count", [
    (0.60, "success", 1), (0.50, "correction_limit", 3),
])
def test_bounded_attempts(tmp_path, monkeypatch, diameter, status, count):
    propose = Mock(return_value=json.dumps({"diameter_m": diameter, "width_m": 0.12}))
    monkeypatch.setattr(supervised, "simulated_proposal", propose)
    report = run(tmp_path)
    assert report["status"] == status
    assert report["corrections_applied"] == count - 1
    assert len(report["attempts"]) == propose.call_count == count


@pytest.mark.parametrize("proposal", [
    "import bpy", '{"diameter_m":true,"width_m":0.12}',
    '{"diameter_m":0.6,"width_m":0.12,"target":"Cube"}',
    '{"diameter_m":NaN,"width_m":0.12}', '{"diameter_m":0.6,"width_m":0}',
    '{"diameter_m":0.6,"diameter_m":0.55,"width_m":0.12}',
    '{"diameter_m":"0.6","width_m":0.12}',
])
def test_reject_untrusted_proposals_before_execution(tmp_path, monkeypatch, proposal):
    monkeypatch.setattr(supervised, "simulated_proposal", lambda _: proposal)
    apply = AsyncMock()
    monkeypatch.setattr(TyreScene, "apply", apply)
    report = run(tmp_path)
    assert (report["status"], report["stage"]) == ("failed", "validate")
    apply.assert_not_awaited()


def test_no_configuration_without_approval(tmp_path, monkeypatch):
    factory = Mock(side_effect=AssertionError)
    monkeypatch.setattr(supervised, "configured_gateway", factory)
    assert run(tmp_path, paid=True)["status"] == "declined"
    factory.assert_not_called()


def fake_paid(tmp_path, monkeypatch):
    # Exercise the real configured gateway, token estimator, pricing and SQLite ledger.
    path = tmp_path / "shared.db"
    monkeypatch.setattr(modeller, "LEDGER_PATH", path)
    monkeypatch.setattr(modeller, "load_config", lambda: {
        "OPENAI_API_KEY": "fixture", "OPENAI_MODEL": "fake",
        "OPENAI_BUDGET_USD": "1", "OPENAI_INPUT_RATE": "2", "OPENAI_OUTPUT_RATE": "10",
    })
    provider = SimpleNamespace(generate=AsyncMock(return_value=ModelResponse(
        '{"diameter_m":0.54,"width_m":0.12}', 100, 20)))
    monkeypatch.setattr(modeller, "OpenAIProvider", lambda **kwargs: provider)
    return provider, SpendingLedger(path)


def test_shared_ledger_blocks_before_provider(tmp_path, monkeypatch):
    provider, ledger = fake_paid(tmp_path, monkeypatch)
    ledger.reserve("other", "fake", Decimal("0.90"), Decimal("1"))
    report = run(tmp_path, paid=True, approve=lambda _: True)
    assert report["status"] == "budget_exhausted"
    assert not report["attempts"][0]["executed"]
    provider.generate.assert_not_awaited()


def test_correction_requires_new_paid_approval(tmp_path, monkeypatch):
    provider, ledger = fake_paid(tmp_path, monkeypatch)
    approve = Mock(side_effect=[True, False])
    report = run(tmp_path, paid=True, approve=approve)
    assert approve.call_count == 2
    provider.generate.assert_awaited_once()
    assert report["status"] == "declined"
    assert report["corrections_applied"] == 0
    assert ledger.totals()["spent"] == Decimal(report["settled_cost_usd"]) == Decimal("0.0004")
    assert ledger.totals()["reserved"] == 0


def test_uncertain_provider_failure_retains_reservation(tmp_path, monkeypatch):
    provider, ledger = fake_paid(tmp_path, monkeypatch)
    provider.generate.side_effect = RuntimeError("sensitive provider details")
    report = run(tmp_path, paid=True, approve=lambda _: True)
    provider.generate.assert_awaited_once()
    assert report["status"] == "failed"
    assert "sensitive" not in json.dumps(report)
    assert ledger.totals()["reserved"] > 0


def test_inventory_drift_during_approval_stops_before_mutation(tmp_path, monkeypatch):
    monkeypatch.setattr(TyreScene, "inventory", AsyncMock(side_effect=[{}, {"Cube": "MESH"}]))
    session = AsyncMock()
    report = run(tmp_path, session=session, approve=lambda _: True)
    assert report["status"] == "failed"
    assert not report["object_may_remain"]
    session.call_tool.assert_not_awaited()


def test_rejected_blender_edit(tmp_path, monkeypatch):
    monkeypatch.setattr(TyreScene, "inventory", AsyncMock(return_value={}))
    session = AsyncMock()
    report = run(tmp_path, session=session)
    assert report["status"] == "declined"
    session.call_tool.assert_not_awaited()


def test_measurement_failure_stops_without_correction(tmp_path, monkeypatch):
    monkeypatch.setattr(TyreScene, "measure", AsyncMock(side_effect=RuntimeError("no target")))
    report = run(tmp_path)
    assert report["stage"] == "measure" and report["status"] == "failed"
    assert len(report["attempts"]) == 1


@pytest.mark.parametrize("fault", ["wrong_owner", "replaced", "shared_mesh", "wrong_scene", None])
def test_trusted_correction_checks_identity_before_scaling(monkeypatch, fault):
    class Object(dict):
        type = "MESH"
        session_uid = 2
        data = SimpleNamespace(session_uid=3, users=1)
        scale = (1, 1, 1)
        parent = library = animation_data = None
        children = modifiers = constraints = ()
        users_scene = ("Scene",)

    obj = Object()
    other = Object()
    session = AsyncMock()
    scene = TyreScene(session)
    scene.identity = (1, 2, 3)
    obj["experiment_15_owner"] = scene.owner if fault != "wrong_owner" else "other"
    if fault == "replaced":
        obj.session_uid = 5
    if fault == "shared_mesh":
        obj.data.users = 2
    context = SimpleNamespace(
        mode="OBJECT", view_layer=SimpleNamespace(update=lambda: None),
        scene=SimpleNamespace(session_uid=4 if fault == "wrong_scene" else 1,
                              objects={scene.target: obj, "Other": other}),
    )
    monkeypatch.setitem(sys.modules, "bpy", SimpleNamespace(context=context))

    async def execute(name, arguments):
        assert name == "execute_blender_code"
        output = StringIO()
        with redirect_stdout(output):
            exec(compile(arguments["code"], "<trusted correction>", "exec"), {})
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=output.getvalue())])

    session.call_tool.side_effect = execute
    if fault:
        with pytest.raises(ValueError, match="ownership"):
            asyncio.run(scene.apply(Dimensions(0.54, 0.12)))
        assert obj.scale == (1, 1, 1)
    else:
        asyncio.run(scene.apply(Dimensions(0.54, 0.12)))
        assert obj.scale == pytest.approx((0.9, 1, 0.9))
    assert other.scale == (1, 1, 1)


def test_budget_exhausted_between_rounds(tmp_path, monkeypatch):
    provider, ledger = fake_paid(tmp_path, monkeypatch)

    def approve(_):
        if provider.generate.await_count:
            # Another agent has committed the remaining shared allowance.
            ledger.reserve("other", "fake", Decimal("0.8996"), Decimal("0.90"))
        return True

    report = run(tmp_path, paid=True, approve=approve)
    assert report["status"] == "budget_exhausted"
    assert report["corrections_applied"] == 0
    assert report["attempts"][0]["decision"] == "correct_dimensions"
    assert not report["attempts"][1]["executed"]
    provider.generate.assert_awaited_once()


def test_unrecoverable_capture_does_not_retry_or_clean_up(tmp_path, monkeypatch):
    scene = TyreScene(session=AsyncMock())
    scene.inventory = AsyncMock(side_effect=[{}, {}, {scene.target: "MESH"}])
    scene.apply = AsyncMock()
    scene.measure = AsyncMock()
    monkeypatch.setattr(supervised, "TyreScene", lambda _: scene)
    monkeypatch.setattr(supervised, "capture_target", AsyncMock(side_effect=RuntimeError("fallback")))
    report = run(tmp_path, session=scene.session, approve=lambda _: True)
    assert report["status"] == "failed" and report["stage"] == "observe"
    assert report["object_may_remain"]
    scene.apply.assert_awaited_once()
    scene.measure.assert_not_awaited()
    scene.session.call_tool.assert_not_awaited()
