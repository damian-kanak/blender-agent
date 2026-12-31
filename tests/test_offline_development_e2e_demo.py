"""Regression tests for the offline development E2E demo (Experiment 19C C7)."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from blender_agent.coordination.models import CoordinationRunReport
from blender_agent.development.coordination import FULL_COORDINATION_TASK_IDS
from examples.offline_development_e2e_demo import (
    DEMO_BRANCH,
    _GIT_ENV_KEYS,
    _ISOLATED_ENV_KEYS,
    build_json_report,
    create_disposable_coordination_repo,
    isolated_demo_environment,
    run_demo,
    run_full_workflow,
    run_recovery_demo,
)
from tests.test_dev_full_coordination import SIMULATED_PR_NUMBER, SIMULATED_PR_URL, git


def _sentinel_environ() -> dict[str, str | None]:
    return {
        "PATH": f"/sentinel-marker/bin{os.pathsep}{os.environ.get('PATH', '')}",
        "GIT_AUTHOR_NAME": "Sentinel",
        "GIT_AUTHOR_EMAIL": "sentinel@example.org",
        "GIT_COMMITTER_NAME": "Sentinel",
        "GIT_COMMITTER_EMAIL": "sentinel@example.org",
        "GIT_CONFIG_GLOBAL": "/sentinel/global.gitconfig",
    }


def _apply_environ(values: dict[str, str | None]) -> dict[str, str | None]:
    backup = {key: os.environ.get(key) for key in values}
    for key, value in values.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    return backup


def _assert_environ_matches(values: dict[str, str | None]) -> None:
    for key, expected in values.items():
        assert os.environ.get(key) == expected


@pytest.fixture
def e2e_workspace(tmp_path: Path):
    with isolated_demo_environment(gh_bin_dir=tmp_path / "bin"):
        create_disposable_coordination_repo(tmp_path)
        yield tmp_path / "project"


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
    with isolated_demo_environment(gh_bin_dir=tmp_path / "bin"):
        create_disposable_coordination_repo(tmp_path)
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


def test_isolated_demo_environment_restores_git_and_path():
    sentinel = _sentinel_environ()
    backup = _apply_environ(sentinel)
    try:
        with isolated_demo_environment(gh_bin_dir=Path("/tmp/offline-demo-gh-stub")):
            for key in _GIT_ENV_KEYS:
                assert os.environ.get(key) != sentinel.get(key)
            assert str(Path("/tmp/offline-demo-gh-stub")) in os.environ.get("PATH", "")
        _assert_environ_matches(sentinel)
    finally:
        for key, value in backup.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def test_run_demo_restores_environment_after_success(monkeypatch: pytest.MonkeyPatch):
    sentinel = _sentinel_environ()
    backup = _apply_environ(sentinel)
    try:
        monkeypatch.setattr(
            "examples.offline_development_e2e_demo.run_full_workflow",
            lambda repo_root, **kwargs: CoordinationRunReport(
                run_id=kwargs.get("run_id", "stub"),
                status="success",
                execution_order=list(FULL_COORDINATION_TASK_IDS),
            ),
        )
        monkeypatch.setattr(
            "examples.offline_development_e2e_demo.build_json_report",
            lambda report, repo_root, **kwargs: {"status": "success"},
        )
        document = run_demo()
        assert document["status"] == "success"
        _assert_environ_matches(sentinel)
        for key in _ISOLATED_ENV_KEYS:
            assert os.environ.get(key) == sentinel.get(key)
    finally:
        for key, value in backup.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def test_run_demo_restores_environment_after_workflow_failure(monkeypatch: pytest.MonkeyPatch):
    sentinel = _sentinel_environ()
    backup = _apply_environ(sentinel)
    try:

        def _fail(repo_root, **kwargs):
            raise RuntimeError("workflow exploded")

        monkeypatch.setattr("examples.offline_development_e2e_demo.run_full_workflow", _fail)
        with pytest.raises(RuntimeError, match="workflow exploded"):
            run_demo()
        _assert_environ_matches(sentinel)
    finally:
        for key, value in backup.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def test_run_demo_restores_environment_after_reported_failure(monkeypatch: pytest.MonkeyPatch):
    sentinel = _sentinel_environ()
    backup = _apply_environ(sentinel)
    try:
        monkeypatch.setattr(
            "examples.offline_development_e2e_demo.run_full_workflow",
            lambda repo_root, **kwargs: CoordinationRunReport(
                run_id="stub",
                status="failed",
            ),
        )
        with pytest.raises(SystemExit):
            run_demo()
        _assert_environ_matches(sentinel)
    finally:
        for key, value in backup.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value