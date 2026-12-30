import asyncio
import json
import math
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from blender_agent.agents import assembly, supervised
from blender_agent.blender.experimental_tyre import Dimensions
from blender_agent.blender.wheel import RimDimensions, RimScene, WheelPart, verify_fit
from blender_agent.budget.ledger import SpendingLedger
from blender_agent.budget.pricing import ModelPricing
from blender_agent.llm.gateway import ModelGateway, ModelResponse


def run(tmp_path, **options):
    path = tmp_path / "wheel"
    report = asyncio.run(assembly.assemble(path, **options))
    assert json.loads((path / "report.json").read_text()) == json.loads(json.dumps(report))
    return report


@pytest.fixture
def wheel():
    parts = [WheelPart(None, None, {}, "tyre"), RimScene(None, None, {}, "rim")]
    parts[0].dimensions = Dimensions(0.60, 0.12)
    parts[1].dimensions = RimDimensions(0.36, 0.09)
    return parts, [p.simulated_points() for p in parts]


def test_default_independent_corrections(tmp_path, monkeypatch):
    gateway = Mock(side_effect=AssertionError)
    monkeypatch.setattr(supervised, "configured_gateway", gateway)
    report = run(tmp_path)
    gateway.assert_not_called()
    assert report["status"] == "success"
    assert report["paid_responses"] == 0
    assert Decimal(report["settled_cost_usd"]) == 0
    assert report["components"]["tyre"]["target"] != report["components"]["rim"]["target"]
    for kind, diameter in (("tyre", 0.60), ("rim", 0.36)):
        component = report["components"][kind]
        assert component["corrections_applied"] == 1
        first, second = component["attempts"]
        assert first["decision"] == "correct_dimensions"
        assert second["decision"] == "accept_dimensions"
        assert second["proposal"]["diameter_m"] == pytest.approx(diameter)
        for attempt in component["attempts"]:
            assert attempt["delta_from_baseline"] == {
                "added": [component["target"]], "removed": [], "type_changed": []}
            assert attempt["geometry"]["target"] == component["target"]
    fit = report["assembly"]
    assert all(fit["checks"].values())
    assert fit["tyre"]["inner_diameter_m"] == pytest.approx(0.36)
    assert fit["rim"]["inner_diameter_m"] == pytest.approx(0.32)
    assert fit["min_side_margin_m"] == pytest.approx(0.015)
    with pytest.raises(FileExistsError):
        run(tmp_path)


@pytest.mark.parametrize("offset,check", [
    ((0.0015, 0, 0), "concentricity"),
    ((0, 0.0015, 0), "axial_centring"),
    ((0, 0.02, 0), "axial_fit"),
])
def test_offset(wheel, offset, check):
    parts, points = wheel
    points[1] = [tuple(a+b for a, b in zip(p, offset)) for p in points[1]]
    result = verify_fit(parts, points)
    assert not result["passed"] and not result["checks"][check]
    if check != "axial_fit":
        assert result["checks"]["component_bounds"]


def test_tilt(wheel):
    parts, points = wheel
    angle = math.radians(2)
    c, s = math.cos(angle), math.sin(angle)
    points[1] = [(2+(x-2)*c-y*s, (x-2)*s+y*c, z) for x, y, z in points[1]]
    result = verify_fit(parts, points)
    assert not result["checks"]["axle_alignment"]
    assert result["axis_angle_deg"] == pytest.approx(2)


@pytest.mark.parametrize("component,index,check", [
    (0, 6, "radial_fit"), (1, 2, "profiles"), (1, 0, "radial_fit"),
])
def test_bad_seat_or_bore_with_valid_outer_bounds(wheel, component, index, check):
    parts, points = wheel
    x, y, z = points[component][index]
    points[component][index] = (x - 0.004, y, z)
    result = verify_fit(parts, points)
    assert result["checks"]["component_bounds"]
    assert not result["passed"] and not result["checks"][check]


def test_missing_measurements_fail_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(assembly, "assembly_points", AsyncMock(return_value=[[], []]))
    report = run(tmp_path)
    assert report["status"] == "failed" and report["stage"] == "assembly"
    assert report["assembly"] is None


def test_inventory_changed_before_rim(tmp_path, monkeypatch):
    monkeypatch.setattr(RimScene, "inventory", AsyncMock(return_value={"unexpected": "MESH"}))
    apply = AsyncMock()
    monkeypatch.setattr(RimScene, "apply", apply)
    result = run(tmp_path)
    assert result["status"] == "failed" and result["stage"] == "rim"
    assert result["components"]["rim"]["attempts"] == []
    apply.assert_not_awaited()


def test_rim_cannot_use_tyre_dimensions():
    with pytest.raises(ValueError):
        RimDimensions.parse('{"diameter_m":0.60,"width_m":0.12}')
    with pytest.raises(ValueError):
        RimDimensions.parse('{"diameter_m":0.36,"width_m":0.09,"target":"Tyre"}')


def test_no_paid_approval_stops_before_gateway(tmp_path, monkeypatch):
    factory = Mock()
    monkeypatch.setattr(supervised, "configured_gateway", factory)
    report = run(tmp_path, paid=True)
    assert report["status"] == "declined"
    assert list(report["components"]) == ["tyre"]
    factory.assert_not_called()


def test_rim_shares_persistent_budget_with_tyre(tmp_path, monkeypatch):
    provider = SimpleNamespace(generate=AsyncMock(return_value=ModelResponse(
        '{"diameter_m":0.6,"width_m":0.12}', 100, 20)))
    db = tmp_path / "ledger.db"

    def gateway():
        return ModelGateway(provider, SpendingLedger(db),
                            ModelPricing(Decimal("2"), Decimal("10")), "mock", Decimal("0.09"))

    def approve(_):
        if provider.generate.await_count:
            SpendingLedger(db).reserve("other", "mock", Decimal("0.0896"), Decimal("0.09"))
        return True

    monkeypatch.setattr(supervised, "configured_gateway", gateway)
    report = run(tmp_path, paid=True, approve=approve)
    assert report["components"]["tyre"]["status"] == "success"
    assert report["stage"] == "rim" and report["status"] == "budget_exhausted"
    assert Decimal(report["settled_cost_usd"]) == Decimal("0.0004")
    assert report["paid_responses"] == 1
    provider.generate.assert_awaited_once()


def test_rim_correction_cannot_scale_tyre(monkeypatch):
    import sys

    class Tyre(dict):
        type = "MESH"
        scale = (1, 1, 1)

    tyre = Tyre(experiment_15_owner="tyre-owner")
    session = AsyncMock()
    rim = RimScene(session, 12, {}, "rim")
    rim.identity = (12, 21, 22)
    # A different object's name now resolves to the expected target.
    context = SimpleNamespace(mode="OBJECT", scene=SimpleNamespace(
        session_uid=12, objects={rim.target: tyre}))
    monkeypatch.setitem(sys.modules, "bpy", SimpleNamespace(context=context))

    async def execute(name, arguments):
        assert name == "execute_blender_code"
        exec(compile(arguments["code"], "<rim correction>", "exec"), {})

    session.call_tool.side_effect = execute
    with pytest.raises(ValueError, match="ownership"):
        asyncio.run(rim.apply(RimDimensions(0.34, 0.09)))
    assert tyre.scale == (1, 1, 1)


def test_assembly_rejects_distorted_rim_after_component_success(tmp_path, monkeypatch):
    original = RimScene.simulated_points

    def bent_edge(self):
        points = original(self)
        x, y, z = points[0]
        points[0] = (x-0.005, y, z)
        return points

    monkeypatch.setattr(RimScene, "simulated_points", bent_edge)
    report = run(tmp_path)
    assert all(part["status"] == "success" for part in report["components"].values())
    assert report["status"] == "rejected"
    assert not report["assembly"]["checks"]["radial_fit"]
