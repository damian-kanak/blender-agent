"""A5.1 live demo wiring regression (mocked, no paid calls)."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from blender_agent.development.coordination import with_model_implement_specification, full_coordination_tasks
from blender_agent.development.live_implement_harness import (
    LIVE_IMPLEMENT_ALLOWED_PATHS,
    LIVE_IMPLEMENT_EXPECTED_PRINT_LITERAL,
    LIVE_IMPLEMENT_TASK_INSTRUCTION,
)
from blender_agent.development.providers import IMPLEMENTER_TASK_ID
from examples.offline_intelligent_implementer_e2e_demo import (
    build_json_report,
    write_demo_reports,
)
from tests.test_dev_full_coordination import BRANCH, coordination_repo
from tests.test_dev_model_coordination import _model_stack, _unexpected_predefined_patch
from blender_agent.development.coordination import run_full_development_coordination


def test_live_task_spec_uses_shared_instruction_and_app_only_paths():
    tasks = with_model_implement_specification(
        full_coordination_tasks(BRANCH),
        source_files=("src/app.py",),
        instruction=LIVE_IMPLEMENT_TASK_INSTRUCTION,
        allowed_paths=LIVE_IMPLEMENT_ALLOWED_PATHS,
        validate_print_literal=LIVE_IMPLEMENT_EXPECTED_PRINT_LITERAL,
    )
    implement = next(task for task in tasks if task.task_id == IMPLEMENTER_TASK_ID)
    assert implement.instruction == LIVE_IMPLEMENT_TASK_INSTRUCTION
    assert implement.specification["allowed_paths"] == ["src/app.py"]
    assert implement.specification["validate_print_literal"] == "world"


def test_validate_print_literal_rejects_unsafe_patch(coordination_repo: Path):
    def unsafe_patch() -> str:
        return (
            "diff --git a/src/app.py b/src/app.py\n"
            "--- a/src/app.py\n"
            "+++ b/src/app.py\n"
            "@@ -1 +1,2 @@\n"
            "-print('hello')\n"
            "+import os\n"
            "+print('world')\n"
        )

    report = asyncio.run(
        run_full_development_coordination(
            run_id="live-demo-validate",
            repo_root=coordination_repo,
            branch=BRANCH,
            patch_provider=_unexpected_predefined_patch,
            model_patch_provider=_model_stack(coordination_repo, patch_text=unsafe_patch()),
            model_implement_source_files=("src/app.py",),
            model_implement_instruction=LIVE_IMPLEMENT_TASK_INSTRUCTION,
            model_implement_allowed_paths=LIVE_IMPLEMENT_ALLOWED_PATHS,
            model_validate_print_literal=LIVE_IMPLEMENT_EXPECTED_PRINT_LITERAL,
        )
    )
    assert report.status == "failed"
    assert report.outcomes["implement_change"].status == "failed"
    failed = report.outcomes["implement_change"]
    assert failed.result is not None
    assert failed.result.reason == "live_demo_app_must_only_print_literal"


def test_failed_live_run_preserves_report(coordination_repo: Path):
    report = asyncio.run(
        run_full_development_coordination(
            run_id="live-failed-report",
            repo_root=coordination_repo,
            branch=BRANCH,
            patch_provider=_unexpected_predefined_patch,
            model_patch_provider=_model_stack(coordination_repo, patch_text="not a unified diff"),
            model_implement_source_files=("src/app.py",),
            model_implement_instruction=LIVE_IMPLEMENT_TASK_INSTRUCTION,
            model_implement_allowed_paths=LIVE_IMPLEMENT_ALLOWED_PATHS,
            model_validate_print_literal=LIVE_IMPLEMENT_EXPECTED_PRINT_LITERAL,
        )
    )
    assert report.status == "failed"
    document = build_json_report(
        report,
        coordination_repo,
        live=True,
        cost_estimate={"max_model_requests": 1},
    )
    write_demo_reports(document, coordination_repo)
    report_path = coordination_repo / "output" / "offline_intelligent_implementer_e2e_report.json"
    assert report_path.is_file()
    assert document["workflow"]["acceptance_claimed"] is False