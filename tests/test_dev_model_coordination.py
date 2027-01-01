"""Coordinator wiring for ModelPatchProvider (Experiment 20A A4)."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from blender_agent.development.coordination import (
    coordination_tasks_for_implement_mode,
    full_coordination_tasks,
    run_full_development_coordination,
    run_partial_development_coordination,
    with_model_implement_specification,
)
from blender_agent.development.offline_model_harness import create_disposable_model_patch_provider
from blender_agent.development.providers import IMPLEMENTER_TASK_ID
from blender_agent.development.specifications import DevelopmentError
from tests.test_dev_full_coordination import (
    BRANCH,
    app_patch,
    coordination_repo,
    finish_with_synced_remote,
)

MODEL_SOURCES = ("src/app.py",)


def _unexpected_predefined_patch(_task, _context) -> str:
    raise DevelopmentError("predefined_patch_not_used")


def _model_stack(repo_root: Path, *, patch_text: str):
    ledger_path = repo_root / "output" / "ledger.json"
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    model_provider, _ledger = create_disposable_model_patch_provider(
        ledger_path,
        patch_text=patch_text,
    )
    return model_provider


def test_with_model_implement_specification_only_changes_implement_task():
    tasks = full_coordination_tasks(BRANCH)
    updated = with_model_implement_specification(tasks, source_files=MODEL_SOURCES)
    implement = next(task for task in updated if task.task_id == IMPLEMENTER_TASK_ID)
    assert implement.specification["source_files"] == list(MODEL_SOURCES)
    for task in updated:
        if task.task_id != IMPLEMENTER_TASK_ID:
            original = next(t for t in tasks if t.task_id == task.task_id)
            assert task == original


def test_coordination_tasks_require_source_files_when_model_provider_set():
    tasks = full_coordination_tasks(BRANCH)
    with pytest.raises(DevelopmentError, match="model_implement_source_files_required"):
        coordination_tasks_for_implement_mode(
            tasks,
            model_patch_provider=_model_stack(Path("/tmp/unused"), patch_text=app_patch()),
            model_implement_source_files=None,
        )


def test_full_coordination_with_model_patch_succeeds(coordination_repo: Path):
    report = asyncio.run(
        run_full_development_coordination(
            run_id="model-full-success",
            repo_root=coordination_repo,
            branch=BRANCH,
            patch_provider=_unexpected_predefined_patch,
            model_patch_provider=_model_stack(coordination_repo, patch_text=app_patch()),
            model_implement_source_files=MODEL_SOURCES,
            finish_provider=finish_with_synced_remote,
        )
    )
    assert report.status == "success"
    usage = report.outcomes["implement_change"].result.outputs["patch_generation"]
    assert usage["paid_responses"] == 1


def test_full_coordination_predefined_patch_unchanged(coordination_repo: Path):
    """Without model provider, fixture patch path still works."""
    report = asyncio.run(
        run_full_development_coordination(
            run_id="predefined-full-success",
            repo_root=coordination_repo,
            branch=BRANCH,
            patch_provider=lambda task, context: app_patch(),
            finish_provider=finish_with_synced_remote,
        )
    )
    assert report.status == "success"
    outputs = report.outcomes["implement_change"].result.outputs
    assert "patch_generation" not in outputs


def test_model_rejected_patch_skips_commit_and_tests(coordination_repo: Path):
    report = asyncio.run(
        run_partial_development_coordination(
            run_id="model-partial-reject",
            repo_root=coordination_repo,
            branch=BRANCH,
            patch_provider=_unexpected_predefined_patch,
            model_patch_provider=_model_stack(coordination_repo, patch_text="not a unified diff"),
            model_implement_source_files=MODEL_SOURCES,
        )
    )
    assert report.status == "failed"
    assert report.outcomes["implement_change"].status == "failed"
    assert report.outcomes["commit_change"].status == "skipped"
    assert report.outcomes["run_tests"].status == "skipped"