import asyncio
from decimal import Decimal
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from blender_agent.agents import live_wheel, modeller, supervised
from blender_agent.budget.ledger import SpendingLedger
from blender_agent.budget.official_pricing import verify_configured_pricing
from blender_agent.llm.gateway import ModelResponse


VALID_CONFIG = {
    "OPENAI_API_KEY": "fixture",
    "OPENAI_MODEL": "gpt-6-luna",
    "OPENAI_BUDGET_USD": "1",
    "OPENAI_INPUT_RATE": "0.10",
    "OPENAI_OUTPUT_RATE": "0.50",
}
REQUEST_COST = Decimal("0.000020")


def run(tmp_path, **options):
    path = tmp_path / "live"
    report = asyncio.run(live_wheel.run_live_wheel(path, **options))
    assert json.loads((path / "report.json").read_text()) == json.loads(json.dumps(report))
    return report


def fake_paid(tmp_path, monkeypatch, text='{"diameter_m":0.6,"width_m":0.12}'):
    path = tmp_path / "shared.db"
    monkeypatch.setattr(modeller, "LEDGER_PATH", path)
    monkeypatch.setattr(modeller, "load_config", lambda: VALID_CONFIG)
    monkeypatch.setattr(live_wheel, "LEDGER_PATH", path)
    monkeypatch.setattr(live_wheel, "load_config", lambda: VALID_CONFIG)
    provider = SimpleNamespace(generate=AsyncMock(side_effect=lambda prompt, max_output_tokens: ModelResponse(
        '{"diameter_m":0.36,"width_m":0.09}' if "rim" in prompt.lower() else text,
        100, 20,
    )))
    monkeypatch.setattr(modeller, "OpenAIProvider", lambda **kwargs: provider)
    return provider, SpendingLedger(path)


def test_default_offline_matches_experiment_16_without_credentials(tmp_path, monkeypatch):
    gateway = Mock(side_effect=AssertionError)
    config = Mock(side_effect=AssertionError)
    monkeypatch.setattr(supervised, "configured_gateway", gateway)
    monkeypatch.setattr(live_wheel, "load_config", config)
    monkeypatch.setattr(modeller, "load_config", config)
    report = run(tmp_path)
    gateway.assert_not_called()
    config.assert_not_called()
    assert report["status"] == "success"
    assert report["paid_responses"] == 0
    assert Decimal(report["settled_cost_usd"]) == 0
    assert report["input_tokens"] == report["output_tokens"] == 0
    assert report["matches_experiment_16_baseline"]
    assert report["corrections"] == {"tyre": 1, "rim": 1}
    assert report["comparison"]["status_match"]
    assert report["comparison"]["paid_response_delta"] == 0
    assert report["modelling_seconds"] >= 0
    assert report["elapsed_seconds"] >= report["modelling_seconds"]
    with pytest.raises(FileExistsError):
        run(tmp_path)


def test_paid_decline_skips_gateway(tmp_path, monkeypatch):
    provider, ledger = fake_paid(tmp_path, monkeypatch)
    report = run(tmp_path, paid=True)
    assert report["matches_experiment_16_baseline"]
    assert report["status"] == "declined"
    assert report["reason"] == "estimate_declined"
    assert report["paid_responses"] == 0
    assert "experiment_estimate" in report
    provider.generate.assert_not_awaited()
    assert ledger.totals()["spent"] == 0


def test_preflight_records_prices_budget_and_ledger(tmp_path, monkeypatch):
    provider, ledger = fake_paid(tmp_path, monkeypatch)
    report = run(tmp_path, paid=True, approve=lambda _: True)
    preflight = report["pricing_preflight"]
    assert preflight["model"] == "gpt-6-luna"
    assert preflight["input_rate"] == "0.10"
    assert preflight["output_rate"] == "0.50"
    assert preflight["pricing_verified"] is True
    assert preflight["budget_usd"] == "1"
    assert preflight["usable_limit_usd"] == "0.90"
    assert Decimal(preflight["available_usd"]) == Decimal("0.90")
    estimate = report["experiment_estimate"]
    assert estimate["max_requests"] == 6
    assert Decimal(estimate["estimated_maximum_cost_usd"]) > 0
    assert estimate["budget_sufficient"] is True
    assert "OPENAI_API_KEY" not in json.dumps(report)
    assert "fixture" not in json.dumps(report)
    assert report["status"] == "success"
    assert report["paid_responses"] == provider.generate.await_count == 2
    assert report["input_tokens"] == 200
    assert report["output_tokens"] == 40
    assert Decimal(report["settled_cost_usd"]) == REQUEST_COST * 2
    assert report["corrections"] == {"tyre": 0, "rim": 0}
    assert report["comparison"]["correction_delta"] == {"tyre": -1, "rim": -1}
    assert not report["comparison"]["proposals"]["tyre"]["first_proposal_match"]
    assert report["comparison"]["proposals"]["tyre"]["accepted_proposal_match"]
    assert ledger.totals()["spent"] == REQUEST_COST * 2
    assert ledger.totals()["reserved"] == 0


def test_invalid_pricing_stops_before_provider(tmp_path, monkeypatch):
    provider, ledger = fake_paid(tmp_path, monkeypatch)
    monkeypatch.setattr(live_wheel, "load_config", lambda: {**VALID_CONFIG, "OPENAI_INPUT_RATE": "0"})
    report = run(tmp_path, paid=True, approve=lambda _: True)
    assert report["status"] == "failed"
    assert report["paid_responses"] == 0
    provider.generate.assert_not_awaited()
    assert ledger.totals()["spent"] == 0


def test_inconsistent_official_pricing_stops_before_provider(tmp_path, monkeypatch):
    provider, ledger = fake_paid(tmp_path, monkeypatch)
    monkeypatch.setattr(live_wheel, "load_config",
                        lambda: {**VALID_CONFIG, "OPENAI_INPUT_RATE": "2.00"})
    report = run(tmp_path, paid=True, approve=lambda _: True)
    assert report["status"] == "failed"
    assert "official" in report["reason"]
    provider.generate.assert_not_awaited()
    assert ledger.totals()["spent"] == 0


def test_exhausted_ledger_stops_before_provider(tmp_path, monkeypatch):
    provider, ledger = fake_paid(tmp_path, monkeypatch)
    ledger.reserve("other", "gpt-6-luna", Decimal("0.90"), Decimal("0.90"))
    report = run(tmp_path, paid=True, approve=lambda _: True)
    assert report["status"] == "budget_exhausted"
    assert report["paid_responses"] == 0
    provider.generate.assert_not_awaited()


def test_insufficient_budget_for_experiment_estimate_stops(tmp_path, monkeypatch):
    provider, ledger = fake_paid(tmp_path, monkeypatch)
    monkeypatch.setattr(live_wheel, "load_config",
                        lambda: {**VALID_CONFIG, "OPENAI_BUDGET_USD": "0.000001"})
    report = run(tmp_path, paid=True, approve=lambda _: True)
    assert report["status"] == "budget_exhausted"
    assert report["paid_responses"] == 0
    provider.generate.assert_not_awaited()
    assert ledger.totals()["spent"] == 0


def test_each_paid_request_needs_approval(tmp_path, monkeypatch):
    provider, ledger = fake_paid(
        tmp_path, monkeypatch, text='{"diameter_m":0.54,"width_m":0.12}')
    approve = Mock(side_effect=[True, True, False])
    report = run(tmp_path, paid=True, approve=approve)
    assert approve.call_count == 3
    questions = [call.args[0] for call in approve.call_args_list]
    assert "estimated maximum cost" in questions[0]
    assert "Remaining usable budget" in questions[1]
    assert "Estimated request cost" in questions[1]
    provider.generate.assert_awaited_once()
    assert report["status"] == "declined"
    assert report["corrections"]["tyre"] == 0
    assert ledger.totals()["spent"] == Decimal(report["settled_cost_usd"]) == REQUEST_COST


def test_invalid_model_response_stops_without_retry(tmp_path, monkeypatch):
    provider, _ = fake_paid(tmp_path, monkeypatch, text="not-json")
    report = run(tmp_path, paid=True, approve=lambda _: True)
    assert report["status"] == "failed"
    assert report["candidate_reason"]
    provider.generate.assert_awaited_once()
    assert report["paid_responses"] == 1


def test_budget_denial_between_components(tmp_path, monkeypatch):
    provider, ledger = fake_paid(tmp_path, monkeypatch)

    def approve(_):
        if provider.generate.await_count:
            ledger.reserve("other", "gpt-6-luna", Decimal("0.89998"), Decimal("0.90"))
        return True

    report = run(tmp_path, paid=True, approve=approve)
    assert report["status"] == "budget_exhausted"
    assert report["paid_responses"] == 1
    provider.generate.assert_awaited_once()


def test_pricing_preflight_rejects_missing_model(tmp_path):
    with pytest.raises(ValueError, match="OPENAI_MODEL"):
        live_wheel.pricing_preflight(lambda: {**VALID_CONFIG, "OPENAI_MODEL": " "},
                                     tmp_path / "ledger.db")


def test_gateway_rejects_unverified_pricing(tmp_path, monkeypatch):
    provider, ledger = fake_paid(tmp_path, monkeypatch)
    monkeypatch.setattr(modeller, "load_config",
                        lambda: {**VALID_CONFIG, "OPENAI_OUTPUT_RATE": "0.75"})
    report = run(tmp_path, paid=True, approve=lambda _: True)
    assert report["status"] == "failed"
    provider.generate.assert_not_awaited()
    assert ledger.totals()["spent"] == 0


def test_correction_limit_writes_consolidated_comparison(tmp_path, monkeypatch):
    provider, _ = fake_paid(tmp_path, monkeypatch, text='{"diameter_m":0.50,"width_m":0.12}')
    report = run(tmp_path, paid=True, approve=lambda _: True)
    assert report["status"] == "correction_limit"
    assert report["corrections"]["tyre"] == 2
    assert report["comparison"]["status_match"] is False
    assert report["paid_responses"] == provider.generate.await_count == 3
    assert list(report["candidate"]["components"]) == ["tyre"]


def test_official_luna_pricing_matches_standard_short_rates():
    pricing = verify_configured_pricing("gpt-6-luna", "0.10", "0.50")
    assert pricing.input_rate == Decimal("0.10")
    assert pricing.output_rate == Decimal("0.50")
    with pytest.raises(ValueError, match="official"):
        verify_configured_pricing("gpt-6-luna", "0.20", "0.50")
