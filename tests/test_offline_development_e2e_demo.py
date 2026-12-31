"""Regression tests for the offline development E2E demo (Experiment 19C C7)."""
from __future__ import annotations

from pathlib import Path

import pytest

from blender_agent.development.coordination import FULL_COORDINATION_TASK_IDS
from examples.offline_development_e2e_demo import (
    DEMO_BRANCH,
    build_json_report,
    create_disposable_coordination_repo,
    run_full_workflow,
    run_recovery_demo,
)
from tests.test_dev_full_coordination import SIMULATED_PR_NUMBER, SIMULATED_PR_URL, git


@pytest.fixture
def e2e_workspace(tmp_path: Path) -> Path:
    create_disposable_coordination_repo(tmp_path, gh_bin_dir=tmp_path / "bin")
    return tmp_path / "project"


def test_offline_e2e_demo_success_json_report(e2e_workspace: Path):
    report = run_full_workflow(e2e_workspace, run_id="pytest-success")
    document = build_json_report(report, e2e_workspace)

    assert document["status"] == "success"
    assert document["execution_order"] == list(FULL_COORDINATION_TASK_IDS)
    assert set(document["task_outcomes"]) == set(FULL_COORDINATION_TASK_IDS)
    assert all(document["task_outcomes"][task_id]["status"] == "success" for task_id in FULL_COORDINATION_TASK_IDS)

    continuity = document["commit_continuity"]
    assert continuity["handoff_complete"] is True
    assert continuity["evidence_label"] == "simulated_github_pr_metadata"
    assert continuity["pr_number"] == SIMULATED_PR_NUMBER
    assert continuity["pr_url"] == SIMULATED_PR_URL
    assert continuity["finish_status"] == "awaiting_approval"

    assert document["test_results"]["status"] == "success"
    assert document["test_results"]["exit_code"] == 0

    acceptance = document["acceptance"]
    assert acceptance is not None
    assert acceptance["result"] == "passed"
    assert acceptance["commit"] == continuity["commit"]

    handoff = document["pr_handoff"]
    assert handoff["handoff_complete"] is True
    assert handoff["pr_url"] == SIMULATED_PR_URL

    assert document["workflow"]["workflow_mode"] == "full"
    assert document["workflow"]["simulated_evidence"] is True


def test_offline_e2e_demo_recovery_after_scope_plan(tmp_path: Path):
    create_disposable_coordination_repo(tmp_path, gh_bin_dir=tmp_path / "bin")
    repo = tmp_path / "project"
    checkpoint_dir = tmp_path / "checkpoints"

    recovery_demo = run_recovery_demo(repo, checkpoint_dir)
    assert recovery_demo["interrupt_after"] == "scope_plan"
    assert recovery_demo["resumed"] is True
    assert recovery_demo["final_status"] == "success"
    assert recovery_demo["resume_validation"] == "ok"
    assert recovery_demo["app_before_resume"] == "print('hello')"
    assert (repo / "src" / "app.py").read_text(encoding="utf-8") == "print('world')\n"
    assert git(repo, "branch", "--show-current") == DEMO_BRANCH
    assert recovery_demo["handoff_complete"] is True