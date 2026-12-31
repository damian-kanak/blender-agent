"""Partial development workflow via 19B coordinator (Experiment 19C stage C5.3)."""
import asyncio
import json
import os
import subprocess
from pathlib import Path

import pytest

from blender_agent.development.coordination import (
    PARTIAL_COORDINATION_TASK_IDS,
    partial_workflow_execution_metadata,
    run_partial_development_coordination,
    verify_partial_workflow_continuity,
)
from blender_agent.development.specifications import DevelopmentError

TOOLS = Path(__file__).resolve().parents[1] / "tools"
BRANCH = "experiment-19c-partial-coord"


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


@pytest.fixture
def coordination_repo(tmp_path, monkeypatch):
    for field in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{field}_NAME", "Fixture")
        monkeypatch.setenv(f"GIT_{field}_EMAIL", "fixture@example.org")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "init", "--bare", str(tmp_path / "origin"))
    git(root, "remote", "add", "origin", str(tmp_path / "origin"))
    (root / "tools").symlink_to(TOOLS, target_is_directory=True)
    (root / ".gitignore").write_text("output/\n__pycache__/\n.pytest_cache/\n")
    (root / "test_example.py").write_text("def test_example(): assert True\n")
    src = root / "src"
    src.mkdir()
    (src / "app.py").write_text("print('hello')\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "base")
    git(root, "push", "-u", "origin", "main")
    git(root, "switch", "-c", BRANCH)
    checklist = root / f"docs/acceptance/{BRANCH}.json"
    checklist.parent.mkdir(parents=True)
    checklist.write_text('{"criteria":["partial workflow ok"]}\n', encoding="utf-8")
    git(root, "add", checklist)
    git(root, "commit", "-m", "Define experiment acceptance criteria")
    git(root, "commit", "--allow-empty", "-m", "implementation placeholder")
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


def test_partial_workflow_metadata_is_not_full_acceptance():
    meta = partial_workflow_execution_metadata()
    assert meta["workflow_mode"] == "partial"
    assert meta["acceptance_claimed"] is False
    assert meta["stages"] == list(PARTIAL_COORDINATION_TASK_IDS)


def test_partial_coordination_runs_branch_through_tests(coordination_repo: Path):
    base_head = git(coordination_repo, "rev-parse", "HEAD")

    def patch_provider(task, context):
        return app_patch()

    report = asyncio.run(run_partial_development_coordination(
        run_id="partial-success",
        repo_root=coordination_repo,
        branch=BRANCH,
        patch_provider=patch_provider,
    ))
    assert report.status == "success"
    assert report.execution_order == list(PARTIAL_COORDINATION_TASK_IDS)
    continuity = verify_partial_workflow_continuity(report, expected_branch=BRANCH)
    assert continuity["branch"] == BRANCH
    assert continuity["implement_head"] == base_head
    assert continuity["commit"] == git(coordination_repo, "rev-parse", "HEAD")
    assert continuity["tests_head"] == continuity["commit"]
    assert continuity["acceptance_claimed"] is False
    assert (coordination_repo / "src" / "app.py").read_text(encoding="utf-8") == "print('world')\n"
    evidence = json.loads((coordination_repo / "output/evidence/tests.json").read_text(encoding="utf-8"))
    assert evidence["commit"] == continuity["commit"]
    assert evidence["result"] == "passed"


def test_partial_coordination_propagates_implementer_failure(coordination_repo: Path):
    def patch_provider(task, context):
        raise DevelopmentError("patch_blocked")

    report = asyncio.run(run_partial_development_coordination(
        run_id="partial-failure",
        repo_root=coordination_repo,
        branch=BRANCH,
        patch_provider=patch_provider,
    ))
    assert report.status == "failed"
    assert report.outcomes["branch_setup"].status == "success"
    assert report.outcomes["scope_plan"].status == "success"
    assert report.outcomes["implement_change"].status == "failed"
    assert report.outcomes["commit_change"].status == "skipped"
    assert report.outcomes["run_tests"].status == "skipped"
    assert report.outcomes["commit_change"].blocked_by == ("implement_change",)
    assert report.outcomes["run_tests"].blocked_by == ("commit_change",)
    with pytest.raises(DevelopmentError, match="partial_workflow_not_successful"):
        verify_partial_workflow_continuity(report, expected_branch=BRANCH)