"""CLI for wheel feature patch preparation."""
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from examples.wheel_feature_patch_demo import run_demo  # noqa: E402

REPO_ROOT = ROOT

def test_demo_estimate_only_json(tmp_path):
    review_dir = tmp_path / "review"
    document = asyncio.run(
        run_demo(
            repo_root=REPO_ROOT,
            review_dir=review_dir,
            live=False,
            estimate_only=True,
            approve=lambda _q: True,
            json_mode=True,
        ),
    )
    assert document["status"] == "estimate_only"
    assert document["actual_spending"] is False
    assert document["head"]
    assert (review_dir / "preparation.json").is_file()