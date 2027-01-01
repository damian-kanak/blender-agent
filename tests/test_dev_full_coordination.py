"""Full eight-agent development workflow via coordinator (Experiment 19C C5.7)."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from blender_agent.development.agents.orchestrator_finish import _default_finish_provider
from blender_agent.development.coordination import (
    FULL_COORDINATION_TASK_IDS,
    full_workflow_execution_metadata,
    run_full_development_coordination,
    verify_full_coordination_continuity,
)
from blender_agent.development.specifications import DevelopmentError

TOOLS = Path(__file__).resolve().parents[1] / "tools"
BRANCH = "experiment-19c-full-coord"
SIMULATED_PR_NUMBER = 42
SIMULATED_PR_URL = "https://github.com/example.test/blender-agent/pull/42"


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def install_simulated_gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Local gh stub: PR list JSON tracks the repo HEAD (simulated GitHub metadata)."""
    gh = tmp_path / "gh"
    pr_row_template = (
        '[{"number":'
        f'{SIMULATED_PR_NUMBER},"state":"OPEN","isDraft":false,'
        f'"headRefOid":"%s","baseRefName":"main","url":"{SIMULATED_PR_URL}",'
        '"reviewDecision":"","isCrossRepository":false}]'
    )
    gh.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = pr ] && [ "$2" = list ]; then\n'
        '  HEAD=$(git rev-parse HEAD 2>/dev/null) || exit 1\n'
        f"  printf '{pr_row_template}' \"$HEAD\"\n"
        "  exit 0\n"
        "fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])


def sync_origin_branch(repo_root: Path) -> None:
    branch = git(repo_root, "branch", "--show-current")
    git(repo_root, "push", "-u", "origin", f"refs/heads/{branch}:refs/heads/{branch}")


def finish_with_synced_remote(repo_root: Path) -> dict:
    sync_origin_branch(repo_root)
    return _default_finish_provider(repo_root)


@pytest.fixture
def coordination_repo(tmp_path, monkeypatch):
    install_simulated_gh(tmp_path, monkeypatch)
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
    checklist.write_text(
        json.dumps({"modelling_experiment": False, "criteria": ["partial workflow ok"]}) + "\n",
        encoding="utf-8",
    )
    git(root, "add", checklist)
    git(root, "commit", "-m", "Define experiment acceptance criteria")
    git(root, "commit", "--allow-empty", "-m", "implementation placeholder")
    sync_origin_branch(root)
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


def wrong_app_patch() -> str:
    return (
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1 +1 @@\n"
        "-print('hello')\n"
        "+print('wrong')\n"
    )


def test_full_coordination_metadata_labels_simulated_evidence():
    meta = full_workflow_execution_metadata(simulated_github_pr=True, workflow_succeeded=True)
    assert meta["workflow_mode"] == "full"
    assert meta["simulated_evidence"] is True
    assert meta["evidence_label"] == "simulated_github_pr_metadata"
    assert meta["acceptance_claimed"] is True
    assert meta["stages"] == list(FULL_COORDINATION_TASK_IDS)
    failed_meta = full_workflow_execution_metadata(simulated_github_pr=True, workflow_succeeded=False)
    assert failed_meta["acceptance_claimed"] is False


def test_full_coordination_runs_eight_agents_through_handoff(coordination_repo: Path):
    base_head = git(coordination_repo, "rev-parse", "HEAD")

    report = asyncio.run(run_full_development_coordination(
        run_id="full-success",
        repo_root=coordination_repo,
        branch=BRANCH,
        patch_provider=lambda task, context: app_patch(),
        finish_provider=finish_with_synced_remote,
    ))
    assert report.status == "success"
    assert report.execution_order == list(FULL_COORDINATION_TASK_IDS)

    continuity = verify_full_coordination_continuity(
        report,
        expected_branch=BRANCH,
        simulated_github_pr=True,
    )
    assert continuity["evidence_label"] == "simulated_github_pr_metadata"
    assert continuity["handoff_complete"] is True
    assert continuity["handoff_blockers"] == []
    assert continuity["implement_head"] == base_head
    assert continuity["pr_number"] == SIMULATED_PR_NUMBER
    assert continuity["pr_url"] == SIMULATED_PR_URL
    assert continuity["finish_status"] == "awaiting_approval"

    acceptance = json.loads(
        (coordination_repo / "output/evidence/acceptance.json").read_text(encoding="utf-8")
    )
    assert acceptance["commit"] == continuity["commit"]
    assert acceptance["result"] == "passed"
    assert git(coordination_repo, "rev-parse", "main") == git(coordination_repo, "merge-base", "main", "HEAD")


def test_full_coordination_skips_handoff_after_test_failure(coordination_repo: Path):
    report = asyncio.run(run_full_development_coordination(
        run_id="full-test-failure",
        repo_root=coordination_repo,
        branch=BRANCH,
        patch_provider=lambda task, context: wrong_app_patch(),
        finish_provider=finish_with_synced_remote,
    ))
    assert report.status == "failed"
    assert report.outcomes["run_tests"].status == "failed"
    assert report.outcomes["record_acceptance"].status == "skipped"
    assert report.outcomes["orchestrator_finish"].status == "skipped"
    assert report.outcomes["pr_handoff"].status == "skipped"
    assert report.outcomes["pr_handoff"].blocked_by == ("orchestrator_finish",)
    assert report.outcomes["orchestrator_finish"].blocked_by == ("record_acceptance",)
    with pytest.raises(DevelopmentError, match="partial_workflow_not_successful"):
        verify_full_coordination_continuity(report, expected_branch=BRANCH)