"""Model-backed patch provider (Experiment 20A stage A2)."""
import asyncio
import os
import subprocess
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from blender_agent.budget.ledger import SpendingLedger
from blender_agent.budget.pricing import BudgetExceeded, ModelPricing
from blender_agent.development.implementation_context import build_bounded_implementation_context
from blender_agent.development.patch_provider import (
    ModelPatchProvider,
    development_pricing_preflight,
    extract_unified_diff,
)
from blender_agent.development.specifications import DevelopmentError
from blender_agent.llm.gateway import ModelGateway, ModelResponse


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


@pytest.fixture
def git_repo(tmp_path, monkeypatch):
    for field in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{field}_NAME", "Fixture")
        monkeypatch.setenv(f"GIT_{field}_EMAIL", "fixture@example.org")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-b", "experiment-20a-intelligent-implementer")
    src = root / "src"
    src.mkdir()
    (src / "app.py").write_text("print('hello')\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "base")
    return root


def app_patch() -> str:
    return (
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1 +1 @@\n"
        "-print('hello')\n"
        "+print('world')\n"
    )


def invalid_patch() -> str:
    return "this is not a unified diff"


def patch_gateway(tmp_path, *, text: str, input_tokens=40, output_tokens=120):
    provider = SimpleNamespace(
        generate=AsyncMock(return_value=ModelResponse(text, input_tokens, output_tokens)),
    )
    pricing = ModelPricing(Decimal("2"), Decimal("10"))
    ledger = SpendingLedger(tmp_path / "patch.db")
    gateway = ModelGateway(provider, ledger, pricing, model="fake-patch", limit=Decimal("1"))
    expected_cost = pricing.calculate(input_tokens, output_tokens)
    return gateway, ledger, provider, expected_cost


def bounded_context(git_repo: Path):
    return build_bounded_implementation_context(
        git_repo,
        instruction="Change greeting to world",
        source_files=["src/app.py"],
        max_total_bytes=5_000,
    )


def test_extract_unified_diff_accepts_fenced_response():
    fenced = "```diff\n" + app_patch() + "```"
    assert extract_unified_diff(fenced).startswith("diff --git")


def test_approval_prompt_includes_cost_estimate(git_repo, tmp_path):
    gateway, _ledger, _provider, _expected_cost = patch_gateway(tmp_path, text=app_patch())
    questions: list[str] = []
    patch_provider = ModelPatchProvider(
        gateway,
        approve=lambda question: questions.append(question) or False,
        preflight=development_pricing_preflight(gateway),
    )
    with pytest.raises(PermissionError, match="patch_approval_declined"):
        asyncio.run(patch_provider.generate_patch(
            bounded_context(git_repo),
            repo_root=git_repo,
            allowed_paths=["src/"],
            max_loc_delta=20,
        ))
    assert len(questions) == 1
    assert "Estimated request cost" in questions[0]
    assert "Remaining usable budget" in questions[0]


def test_valid_patch_records_usage_and_validates_without_apply(git_repo, tmp_path):
    gateway, ledger, provider, expected_cost = patch_gateway(tmp_path, text=app_patch())
    patch_provider = ModelPatchProvider(
        gateway,
        approve=lambda _question: True,
        preflight=development_pricing_preflight(gateway),
    )
    patch_text, inspection = asyncio.run(patch_provider.generate_patch(
        bounded_context(git_repo),
        repo_root=git_repo,
        allowed_paths=["src/"],
        max_loc_delta=20,
    ))
    assert patch_text == app_patch()
    assert inspection.files == ("src/app.py",)
    assert (git_repo / "src" / "app.py").read_text(encoding="utf-8") == "print('hello')\n"
    usage = patch_provider.patch_usage()
    assert usage["paid_responses"] == 1
    assert usage["patch_validated"] is True
    assert Decimal(usage["settled_cost_usd"]) == expected_cost
    assert ledger.totals()["spent"] == expected_cost
    provider.generate.assert_awaited_once()


def test_invalid_patch_still_records_gateway_usage(git_repo, tmp_path):
    gateway, ledger, provider, expected_cost = patch_gateway(tmp_path, text=invalid_patch())
    patch_provider = ModelPatchProvider(
        gateway,
        approve=lambda _question: True,
        preflight=development_pricing_preflight(gateway),
    )
    with pytest.raises(DevelopmentError, match="invalid_patch"):
        asyncio.run(patch_provider.generate_patch(
            bounded_context(git_repo),
            repo_root=git_repo,
            allowed_paths=["src/"],
            max_loc_delta=20,
        ))
    usage = patch_provider.patch_usage()
    assert usage["paid_responses"] == 1
    assert usage["patch_validated"] is False
    assert ledger.totals()["spent"] == expected_cost
    provider.generate.assert_awaited_once()


def test_declined_approval_skips_gateway_call(git_repo, tmp_path):
    gateway, ledger, provider, _expected_cost = patch_gateway(tmp_path, text=app_patch())
    patch_provider = ModelPatchProvider(
        gateway,
        approve=lambda _question: False,
        preflight=development_pricing_preflight(gateway),
    )
    with pytest.raises(PermissionError, match="patch_approval_declined"):
        asyncio.run(patch_provider.generate_patch(
            bounded_context(git_repo),
            repo_root=git_repo,
            allowed_paths=["src/"],
            max_loc_delta=20,
        ))
    assert patch_provider.patch_usage()["paid_responses"] == 0
    assert ledger.totals()["spent"] == 0
    provider.generate.assert_not_called()


def test_missing_preflight_blocks_before_billing(git_repo, tmp_path):
    gateway, ledger, provider, _expected_cost = patch_gateway(tmp_path, text=app_patch())
    patch_provider = ModelPatchProvider(gateway, approve=lambda _question: True)
    with pytest.raises(DevelopmentError, match="pricing_preflight_required"):
        asyncio.run(patch_provider.generate_patch(
            bounded_context(git_repo),
            repo_root=git_repo,
            allowed_paths=["src/"],
            max_loc_delta=20,
        ))
    assert patch_provider.patch_usage()["paid_responses"] == 0
    assert ledger.totals()["spent"] == 0
    provider.generate.assert_not_called()


def test_invalid_preflight_snapshot_blocks_before_billing(git_repo, tmp_path):
    gateway, ledger, provider, _expected_cost = patch_gateway(tmp_path, text=app_patch())

    def invalid_preflight():
        return {"model": gateway.model, "input_rate": "2"}

    patch_provider = ModelPatchProvider(
        gateway,
        approve=lambda _question: True,
        preflight=invalid_preflight,
    )
    with pytest.raises(DevelopmentError, match="invalid_pricing_preflight"):
        asyncio.run(patch_provider.generate_patch(
            bounded_context(git_repo),
            repo_root=git_repo,
            allowed_paths=["src/"],
            max_loc_delta=20,
        ))
    assert patch_provider.patch_usage()["paid_responses"] == 0
    assert ledger.totals()["spent"] == 0
    provider.generate.assert_not_called()


def test_negative_pricing_rates_block_before_billing(git_repo, tmp_path):
    gateway, ledger, provider, _expected_cost = patch_gateway(tmp_path, text=app_patch())
    patch_provider = ModelPatchProvider(
        gateway,
        approve=lambda _question: True,
        preflight=lambda: {
            "model": gateway.model,
            "input_rate": "-1",
            "output_rate": str(gateway.pricing.output_rate),
            "available_usd": "1",
        },
    )
    with pytest.raises(DevelopmentError, match="invalid_pricing_preflight"):
        asyncio.run(patch_provider.generate_patch(
            bounded_context(git_repo),
            repo_root=git_repo,
            allowed_paths=["src/"],
            max_loc_delta=20,
        ))
    assert patch_provider.patch_usage()["paid_responses"] == 0
    assert ledger.totals()["spent"] == 0
    provider.generate.assert_not_called()


def test_mismatched_preflight_pricing_blocks_before_billing(git_repo, tmp_path):
    gateway, ledger, provider, _expected_cost = patch_gateway(tmp_path, text=app_patch())
    patch_provider = ModelPatchProvider(
        gateway,
        approve=lambda _question: True,
        preflight=lambda: {
            "model": "other-model",
            "input_rate": str(gateway.pricing.input_rate),
            "output_rate": str(gateway.pricing.output_rate),
            "available_usd": "1",
        },
    )
    with pytest.raises(ValueError, match="inconsistent"):
        asyncio.run(patch_provider.generate_patch(
            bounded_context(git_repo),
            repo_root=git_repo,
            allowed_paths=["src/"],
            max_loc_delta=20,
        ))
    assert patch_provider.patch_usage()["paid_responses"] == 0
    assert ledger.totals()["spent"] == 0
    provider.generate.assert_not_called()


def test_budget_rejection_before_approval(git_repo, tmp_path):
    gateway, ledger, provider, _expected_cost = patch_gateway(tmp_path, text=app_patch())
    gateway.limit = Decimal("0.000001")
    patch_provider = ModelPatchProvider(
        gateway,
        approve=lambda _question: True,
        preflight=development_pricing_preflight(gateway),
    )
    with pytest.raises(BudgetExceeded):
        asyncio.run(patch_provider.generate_patch(
            bounded_context(git_repo),
            repo_root=git_repo,
            allowed_paths=["src/"],
            max_loc_delta=20,
        ))
    assert patch_provider.patch_usage()["paid_responses"] == 0
    assert ledger.totals()["spent"] == 0
    provider.generate.assert_not_called()