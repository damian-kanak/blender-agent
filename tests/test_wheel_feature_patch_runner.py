"""Experiment 20B: wheel feature patch preparation runner (mocked gateway)."""
import asyncio
import json
from pathlib import Path

import pytest

from blender_agent.development.model_patch_diagnostics import DEMO_DIAGNOSTICS_FILENAME
from blender_agent.development.wheel_feature_patch import (
    GENERATED_PATCH_FILENAME,
    WHEEL_FEATURE_PATCH_ALLOWED_PATHS,
    bounded_wheel_feature_patch_estimate,
    create_wheel_feature_patch_provider,
    patch_text_sha256,
    prepare_wheel_feature_patch,
    read_repo_revision,
    wheel_feature_diagnostics_path,
    wheel_feature_patch_source_files,
)
from blender_agent.development.implementation_context import build_bounded_implementation_context

REPO_ROOT = Path(__file__).resolve().parents[1]


def _append_line_patch(repo_root: Path) -> str:
    rel = WHEEL_FEATURE_PATCH_ALLOWED_PATHS[0]
    line_count = len((repo_root / rel).read_text(encoding="utf-8").splitlines())
    return (
        f"diff --git a/{rel} b/{rel}\n"
        f"--- a/{rel}\n"
        f"+++ b/{rel}\n"
        f"@@ -{line_count},0 +{line_count},1 @@\n"
        "+# experiment-20b-patch-review\n"
    )


def test_wheel_feature_source_is_only_wheel_blender():
    assert wheel_feature_patch_source_files() == WHEEL_FEATURE_PATCH_ALLOWED_PATHS


def test_bounded_estimate_simulated_includes_fingerprints_and_revision():
    revision = read_repo_revision(REPO_ROOT)
    estimate = bounded_wheel_feature_patch_estimate(
        REPO_ROOT,
        project_root=REPO_ROOT,
        live=False,
    )
    assert estimate["billing_mode"] == "simulated"
    assert estimate["actual_spending"] is False
    assert estimate["max_model_requests"] == 1
    assert estimate["branch"] == revision["branch"]
    assert estimate["head"] == revision["head"]
    assert len(estimate["source_fingerprints"]) == 1
    assert estimate["source_fingerprints"][0]["path"] == WHEEL_FEATURE_PATCH_ALLOWED_PATHS[0]

    context = build_bounded_implementation_context(
        REPO_ROOT,
        instruction="x",
        source_files=[WHEEL_FEATURE_PATCH_ALLOWED_PATHS[0]],
        max_total_bytes=500_000,
    )
    assert estimate["source_fingerprints"][0]["fingerprint"] == context.source_files[0].fingerprint


def test_prepare_estimate_only_writes_review_artifacts(tmp_path):
    review_dir = tmp_path / "review"
    result = asyncio.run(
        prepare_wheel_feature_patch(
            review_dir,
            repo_root=REPO_ROOT,
            project_root=REPO_ROOT,
            approve=lambda _question: True,
            live=False,
            estimate_only=True,
        ),
    )
    assert result["status"] == "estimate_only"
    assert result["actual_spending"] is False
    assert result["branch"] == read_repo_revision(REPO_ROOT)["branch"]
    assert result["head"] == read_repo_revision(REPO_ROOT)["head"]
    assert (review_dir / "source_fingerprints.json").is_file()
    assert (review_dir / "preparation.json").is_file()
    assert not (review_dir / "generated.patch").exists()
    fingerprints = json.loads((review_dir / "source_fingerprints.json").read_text(encoding="utf-8"))
    assert fingerprints["branch"] == result["branch"]
    assert fingerprints["head"] == result["head"]
    assert fingerprints["files"][0]["path"] == WHEEL_FEATURE_PATCH_ALLOWED_PATHS[0]
    preparation = json.loads((review_dir / "preparation.json").read_text(encoding="utf-8"))
    assert preparation["patch_sha256"] is None


def test_prepare_generated_patch_with_mock_gateway(tmp_path):
    review_dir = tmp_path / "review"
    ledger = tmp_path / "ledger.db"
    patch_text = _append_line_patch(REPO_ROOT)
    approvals: list[str] = []

    def approve(question: str) -> bool:
        approvals.append(question)
        return True

    result = asyncio.run(
        prepare_wheel_feature_patch(
            review_dir,
            repo_root=REPO_ROOT,
            project_root=REPO_ROOT,
            approve=approve,
            live=False,
            provider=create_wheel_feature_patch_provider(
                REPO_ROOT,
                approve,
                simulated_ledger_path=ledger,
                simulated_patch_text=patch_text,
                diagnostics_path=wheel_feature_diagnostics_path(review_dir),
            ),
        ),
    )
    assert result["status"] == "patch_prepared"
    assert result["billing_mode"] == "simulated"
    assert result["actual_spending"] is False
    assert result["patch_billing"]["actual_spending"] is False
    assert approvals
    assert (review_dir / "generated.patch").read_text(encoding="utf-8") == patch_text
    assert result["patch_sha256"] == patch_text_sha256(patch_text)
    assert result["patch_paths"] == [WHEEL_FEATURE_PATCH_ALLOWED_PATHS[0]]
    preparation = json.loads((review_dir / "preparation.json").read_text(encoding="utf-8"))
    assert preparation["patch_sha256"] == result["patch_sha256"]


def test_prepare_declined_approval_returns_structured_report(tmp_path):
    review_dir = tmp_path / "review"
    ledger = tmp_path / "ledger.db"
    patch_text = _append_line_patch(REPO_ROOT)

    result = asyncio.run(
        prepare_wheel_feature_patch(
            review_dir,
            repo_root=REPO_ROOT,
            project_root=REPO_ROOT,
            approve=lambda _question: False,
            live=False,
            provider=create_wheel_feature_patch_provider(
                REPO_ROOT,
                lambda _question: False,
                simulated_ledger_path=ledger,
                simulated_patch_text=patch_text,
                diagnostics_path=wheel_feature_diagnostics_path(review_dir),
            ),
        ),
    )
    assert result["status"] == "patch_declined"
    assert result["failure_reason"] == "patch_approval_declined"
    assert not (review_dir / GENERATED_PATCH_FILENAME).exists()


def test_malformed_diff_returns_diagnostics_and_clears_stale_patch(tmp_path):
    review_dir = tmp_path / "review"
    review_dir.mkdir()
    stale = review_dir / GENERATED_PATCH_FILENAME
    stale.write_text("stale-successful-patch\n", encoding="utf-8")
    ledger = tmp_path / "ledger.db"
    invalid_patch = "not a unified diff"

    result = asyncio.run(
        prepare_wheel_feature_patch(
            review_dir,
            repo_root=REPO_ROOT,
            project_root=REPO_ROOT,
            approve=lambda _question: True,
            live=False,
            provider=create_wheel_feature_patch_provider(
                REPO_ROOT,
                lambda _question: True,
                simulated_ledger_path=ledger,
                simulated_patch_text=invalid_patch,
                diagnostics_path=wheel_feature_diagnostics_path(review_dir),
            ),
        ),
    )
    assert result["status"] == "patch_failed"
    assert result["patch_validation_failure"] == "invalid_patch"
    assert result["patch_billing"]["gateway_called"] is True
    assert result["patch_billing"]["actual_spending"] is False
    assert result["patch_billing"].get("settled_cost_usd")
    assert not stale.exists()
    diagnostics_path = review_dir / DEMO_DIAGNOSTICS_FILENAME
    assert diagnostics_path.is_file()
    diagnostics = json.loads(diagnostics_path.read_text(encoding="utf-8"))
    assert diagnostics["patch_validation_failure"] == "invalid_patch"
    assert diagnostics["raw_model_response_redacted"] == invalid_patch
    preparation = json.loads((review_dir / "preparation.json").read_text(encoding="utf-8"))
    assert preparation["status"] == "patch_failed"
    assert preparation["generated_patch_present"] is False
    assert preparation["patch_diagnostics"]["patch_validation_failure"] == "invalid_patch"