"""Coordinated workflow through acceptance recording (Experiment 19C stage C5.4)."""
import asyncio
import json
import os
import subprocess
from pathlib import Path

import pytest

from blender_agent.development.acceptance_observations import acceptance_observations
from blender_agent.development.coordination import (
    ACCEPTANCE_COORDINATION_TASK_IDS,
    acceptance_workflow_execution_metadata,
    run_acceptance_development_coordination,
    verify_acceptance_coordination_continuity,
)
from blender_agent.development.specifications import DevelopmentError

TOOLS = Path(__file__).resolve().parents[1] / "tools"
BRANCH = "experiment-19c-acceptance-coord"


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
    (root / "test_app_output.py").write_text(
        "import subprocess\n"
        "import sys\n"
        "from pathlib import Path\n\n\n"
        "def test_app_prints_expected_line():\n"
        "    out = subprocess.check_output([sys.executable, 'src/app.py'], cwd=Path(__file__).resolve().parent, text=True)\n"
        "    assert out.strip() == 'world'\n",
        encoding="utf-8",
    )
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


def test_acceptance_coordination_metadata():
    meta = acceptance_workflow_execution_metadata()
    assert meta["workflow_mode"] == "partial_with_acceptance"
    assert meta["acceptance_claimed"] is False
    assert meta["stages"] == list(ACCEPTANCE_COORDINATION_TASK_IDS)


def test_acceptance_coordination_records_independent_observations(coordination_repo: Path):
    report = asyncio.run(run_acceptance_development_coordination(
        run_id="acceptance-success",
        repo_root=coordination_repo,
        branch=BRANCH,
        patch_provider=lambda task, context: app_patch(),
    ))
    assert report.status == "success"
    assert report.execution_order == list(ACCEPTANCE_COORDINATION_TASK_IDS)
    continuity = verify_acceptance_coordination_continuity(report, expected_branch=BRANCH)
    assert continuity["acceptance_recorded"] is True
    assert continuity["acceptance_claimed"] is False

    acceptance = json.loads(
        (coordination_repo / "output/evidence/acceptance.json").read_text(encoding="utf-8")
    )
    assert acceptance["commit"] == continuity["commit"]
    assert acceptance["result"] == "passed"
    assert acceptance["criteria"]["partial workflow ok"] is True


def test_acceptance_coordination_blocks_failed_observations(coordination_repo: Path):
    def always_fail_observation(task, context):
        tests = context.completed["run_tests"]
        head = tests.outputs["head"]
        return acceptance_observations(commit=head, criteria={"partial workflow ok": False})

    report = asyncio.run(run_acceptance_development_coordination(
        run_id="acceptance-failed-obs",
        repo_root=coordination_repo,
        branch=BRANCH,
        patch_provider=lambda task, context: app_patch(),
        observation_provider=always_fail_observation,
    ))
    assert report.status == "failed"
    assert report.outcomes["run_tests"].status == "success"
    assert report.outcomes["record_acceptance"].status == "failed"
    assert report.outcomes["record_acceptance"].result.reason == "acceptance_verification_failed"
    assert not (coordination_repo / "output/evidence/acceptance.json").exists()


def test_acceptance_coordination_blocks_stale_observations(coordination_repo: Path):
    stale = "0" * 40

    def stale_observation(task, context):
        return acceptance_observations(commit=stale, criteria={"partial workflow ok": True})

    report = asyncio.run(run_acceptance_development_coordination(
        run_id="acceptance-stale-obs",
        repo_root=coordination_repo,
        branch=BRANCH,
        patch_provider=lambda task, context: app_patch(),
        observation_provider=stale_observation,
    ))
    assert report.status == "failed"
    assert report.outcomes["record_acceptance"].status == "failed"
    assert report.outcomes["record_acceptance"].result.reason == "observations_stale"
    with pytest.raises(DevelopmentError, match="partial_workflow_not_successful"):
        verify_acceptance_coordination_continuity(report, expected_branch=BRANCH)