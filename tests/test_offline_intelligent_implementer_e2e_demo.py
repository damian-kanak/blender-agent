"""Regression tests for Experiment 20A A4 offline model coordination demo."""
from __future__ import annotations

from pathlib import Path

import pytest

from blender_agent.development.coordination import FULL_COORDINATION_TASK_IDS
from examples.offline_intelligent_implementer_e2e_demo import (
    DEMO_BRANCH,
    build_json_report,
    run_full_workflow,
)
from examples.offline_development_e2e_demo import (
    create_disposable_coordination_repo,
    isolated_demo_environment,
)
from tests.test_dev_full_coordination import SIMULATED_PR_NUMBER, SIMULATED_PR_URL, git


@pytest.fixture
def model_e2e_workspace(tmp_path: Path):
    with isolated_demo_environment(gh_bin_dir=tmp_path / "bin"):
        create_disposable_coordination_repo(tmp_path, branch=DEMO_BRANCH)
        yield tmp_path / "project"


def test_model_e2e_success_includes_simulated_billing(model_e2e_workspace: Path):
    report = run_full_workflow(model_e2e_workspace, run_id="pytest-model-success")
    document = build_json_report(report, model_e2e_workspace)

    assert document["status"] == "success"
    assert document["execution_order"] == list(FULL_COORDINATION_TASK_IDS)
    assert document["workflow"]["implement_mode"] == "model_patch_provider"
    assert document["workflow"]["patch_provider_mode"] == "simulated_model_gateway"

    billing = document["patch_billing"]
    assert billing is not None
    assert billing["billing_mode"] == "simulated"
    assert billing["actual_spending"] is False
    assert billing["paid_responses"] >= 1
    assert billing["settled_cost_usd"] is not None

    continuity = document["commit_continuity"]
    assert continuity["handoff_complete"] is True
    assert continuity["pr_number"] == SIMULATED_PR_NUMBER
    assert continuity["pr_url"] == SIMULATED_PR_URL

    assert (model_e2e_workspace / "src" / "app.py").read_text(encoding="utf-8") == "print('world')\n"
    assert document["acceptance"]["result"] == "passed"
    assert git(model_e2e_workspace, "rev-parse", "main") == git(
        model_e2e_workspace, "merge-base", "main", "HEAD"
    )


def test_model_e2e_rejected_patch_blocks_dependent_stages(model_e2e_workspace: Path):
    report = run_full_workflow(
        model_e2e_workspace,
        run_id="pytest-model-reject",
        reject_patch=True,
    )
    document = build_json_report(report, model_e2e_workspace, reject_patch=True)

    assert document["status"] == "failed"
    outcomes = document["task_outcomes"]
    assert outcomes["implement_change"]["status"] == "failed"
    assert outcomes["commit_change"]["status"] == "skipped"
    assert outcomes["run_tests"]["status"] == "skipped"
    assert outcomes["record_acceptance"]["status"] == "skipped"
    assert outcomes["orchestrator_finish"]["status"] == "skipped"
    assert outcomes["pr_handoff"]["status"] == "skipped"
    assert outcomes["commit_change"]["blocked_by"] == ["implement_change"]

    billing = document["patch_billing"]
    assert billing is not None
    assert billing["actual_spending"] is False

    assert (model_e2e_workspace / "src" / "app.py").read_text(encoding="utf-8") == "print('hello')\n"
    assert document["acceptance"] is None
    diagnostics = document.get("patch_diagnostics")
    assert diagnostics is not None
    assert diagnostics["patch_validation_failure"] == "invalid_patch"
    assert document["workflow"]["acceptance_claimed"] is False
    assert document["workflow"]["github_metadata_mode"] == "simulated"
    assert document["workflow"]["model_usage_mode"] == "simulated"


def test_model_e2e_estimate_only_offline(model_e2e_workspace: Path):
    from examples.offline_intelligent_implementer_e2e_demo import build_cost_estimate

    estimate = build_cost_estimate(model_e2e_workspace, live=False)
    assert estimate["max_model_requests"] == 1
    assert estimate["actual_spending"] is False


def test_demo_estimate_only_json_without_workflow(tmp_path: Path):
    from examples.offline_intelligent_implementer_e2e_demo import run_demo

    with isolated_demo_environment(gh_bin_dir=tmp_path / "bin"):
        document = run_demo(workspace=tmp_path, estimate_only=True, live=False)
    assert document["status"] == "estimate_only"
    assert document["cost_estimate"]["billing_mode"] == "simulated"