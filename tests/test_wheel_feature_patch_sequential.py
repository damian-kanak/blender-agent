"""Sequential wheel feature patch CLI runs preserve distinct artifact directories."""
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from blender_agent.development.wheel_feature_patch import (  # noqa: E402
    GENERATED_PATCH_FILENAME,
    WHEEL_FEATURE_PATCH_ALLOWED_PATHS,
    wheel_feature_patch_runs_root,
)
from examples.wheel_feature_patch_demo import (  # noqa: E402
    _append_line_review_patch,
    run_demo,
)

REPO_ROOT = ROOT


def test_sequential_cli_runs_preserve_all_artifact_directories(tmp_path: Path):
    review_base = tmp_path / "feature_patch_review"
    runs_root = wheel_feature_patch_runs_root(review_base)

    estimate = asyncio.run(
        run_demo(
            repo_root=REPO_ROOT,
            review_base=review_base,
            live=False,
            estimate_only=True,
            approve=lambda _q: True,
            json_mode=True,
        ),
    )
    success = asyncio.run(
        run_demo(
            repo_root=REPO_ROOT,
            review_base=review_base,
            live=False,
            estimate_only=False,
            approve=lambda _q: True,
            json_mode=True,
            simulated_patch_text=_append_line_review_patch(REPO_ROOT),
        ),
    )
    failure = asyncio.run(
        run_demo(
            repo_root=REPO_ROOT,
            review_base=review_base,
            live=False,
            estimate_only=False,
            approve=lambda _q: True,
            json_mode=True,
            simulated_patch_text="not a unified diff",
        ),
    )
    repeat_success = asyncio.run(
        run_demo(
            repo_root=REPO_ROOT,
            review_base=review_base,
            live=False,
            estimate_only=False,
            approve=lambda _q: True,
            json_mode=True,
            simulated_patch_text=_append_line_review_patch(REPO_ROOT),
        ),
    )

    assert estimate["status"] == "estimate_only"
    assert success["status"] == "patch_prepared"
    assert failure["status"] == "patch_failed"
    assert repeat_success["status"] == "patch_prepared"

    run_ids = {
        estimate["artifact_run_id"],
        success["artifact_run_id"],
        failure["artifact_run_id"],
        repeat_success["artifact_run_id"],
    }
    assert len(run_ids) == 4

    estimate_dir = Path(estimate["review_dir"])
    success_dir = Path(success["review_dir"])
    failure_dir = Path(failure["review_dir"])
    repeat_dir = Path(repeat_success["review_dir"])

    for path in (estimate_dir, success_dir, failure_dir, repeat_dir):
        assert path.is_dir()
        assert path.parent == runs_root

    assert not (estimate_dir / GENERATED_PATCH_FILENAME).exists()
    assert (success_dir / GENERATED_PATCH_FILENAME).is_file()
    assert not (failure_dir / GENERATED_PATCH_FILENAME).exists()
    assert (repeat_dir / GENERATED_PATCH_FILENAME).is_file()
    assert success_dir != repeat_dir
    assert (success_dir / GENERATED_PATCH_FILENAME).read_text(encoding="utf-8") == (
        repeat_dir / GENERATED_PATCH_FILENAME
    ).read_text(encoding="utf-8")

    assert len(list(runs_root.iterdir())) == 4
    assert (estimate_dir / "preparation.json").is_file()
    assert (failure_dir / "model_patch_diagnostics.json").is_file()