"""Regression: simulated wheel patch runner artifacts visible in project_state."""
import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from blender_agent.development.wheel_feature_patch import (  # noqa: E402
    GENERATED_PATCH_FILENAME,
    WHEEL_FEATURE_PATCH_ALLOWED_PATHS,
    wheel_feature_patch_review_base,
)
from examples.wheel_feature_patch_demo import _append_line_review_patch, run_demo  # noqa: E402

REPO_ROOT = ROOT
PROJECT_STATE = REPO_ROOT / "tools" / "project_state.py"


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(
        [
            "git",
            "-c",
            "user.name=Integration",
            "-c",
            "user.email=test@example.org",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=root,
        text=True,
    ).strip()


def inspect(root: Path) -> dict:
    payload = subprocess.check_output([sys.executable, PROJECT_STATE], cwd=root)
    return json.loads(payload)


def seed_patch_runner_repo(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-b", "main")
    (root / ".gitignore").write_text("output/\n")
    git(root, "add", ".gitignore")
    git(root, "commit", "-m", "base")
    rel = WHEEL_FEATURE_PATCH_ALLOWED_PATHS[0]
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO_ROOT / rel, target)
    git(root, "add", rel)
    git(root, "commit", "-m", "wheel blender stub")


@pytest.fixture
def patch_repo(tmp_path: Path) -> Path:
    root = tmp_path / "patch integration repo"
    seed_patch_runner_repo(root)
    return root


def _run_by_id(report: dict, run_id: str) -> dict:
    for row in report["patch_generation_runs"]:
        if row["run"] == run_id:
            return row
    ids = [row["run"] for row in report["patch_generation_runs"]]
    raise AssertionError(f"run {run_id!r} not in patch_generation_runs: {ids}")


def test_simulated_patch_success_visible_in_project_state(patch_repo: Path):
    review_base = wheel_feature_patch_review_base(patch_repo)
    success = asyncio.run(
        run_demo(
            repo_root=patch_repo,
            review_base=review_base,
            live=False,
            estimate_only=False,
            approve=lambda _question: True,
            json_mode=True,
            simulated_patch_text=_append_line_review_patch(patch_repo),
        ),
    )
    assert success["status"] == "patch_prepared"
    run_id = success["artifact_run_id"]
    review_dir = Path(success["review_dir"])
    assert (review_dir / "preparation.json").is_file()
    assert (review_dir / GENERATED_PATCH_FILENAME).is_file()

    report = inspect(patch_repo)
    row = _run_by_id(report, run_id)
    assert row["record_status"] == "ok"
    assert row["status"] == "patch_prepared"
    assert row["artifacts"]["generated_patch"].endswith(f"runs/{run_id}/{GENERATED_PATCH_FILENAME}")
    assert row["artifacts"]["preparation"].endswith(f"runs/{run_id}/preparation.json")
    assert row["cost"]["status"] == "recorded"
    preparation = row["records"]["preparation"]
    assert preparation["record_status"] == "ok"
    assert preparation["status"] == "patch_prepared"


def test_simulated_patch_failure_visible_in_project_state(patch_repo: Path):
    review_base = wheel_feature_patch_review_base(patch_repo)
    failure = asyncio.run(
        run_demo(
            repo_root=patch_repo,
            review_base=review_base,
            live=False,
            estimate_only=False,
            approve=lambda _question: True,
            json_mode=True,
            simulated_patch_text="not a unified diff",
        ),
    )
    assert failure["status"] == "patch_failed"
    run_id = failure["artifact_run_id"]
    review_dir = Path(failure["review_dir"])
    assert (review_dir / "model_patch_diagnostics.json").is_file()
    assert not (review_dir / GENERATED_PATCH_FILENAME).exists()

    report = inspect(patch_repo)
    row = _run_by_id(report, run_id)
    assert row["record_status"] == "ok"
    assert row["status"] == "patch_failed"
    assert row["failure_reason"] == "invalid_patch"
    assert row["artifacts"]["model_patch_diagnostics"].endswith(
        f"runs/{run_id}/model_patch_diagnostics.json",
    )
    diagnostics = row["records"]["diagnostics"]
    assert diagnostics["record_status"] == "ok"
    assert diagnostics["failure_reason"] == "invalid_patch"
    preparation = row["records"]["preparation"]
    assert preparation["record_status"] == "ok"
    assert preparation["status"] == "patch_failed"