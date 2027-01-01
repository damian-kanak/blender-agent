"""Experiment 20B: prepare a wheel_blender.py patch for human review (no apply).

Each CLI invocation writes a fresh directory under
``output/feature_patch_review/runs/<run-id>/`` so repeated runs keep all evidence.

Offline estimate (no model call):

    uv run python examples/wheel_feature_patch_demo.py --estimate

Offline simulated generation after approval (mock gateway, not paid API):

    uv run python examples/wheel_feature_patch_demo.py --json

Live estimate:

    uv run python examples/wheel_feature_patch_demo.py --live --estimate

Live generation (one billed request after approval):

    uv run python examples/wheel_feature_patch_demo.py --live --json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from blender_agent.development.patch_approval import read_patch_approval
from blender_agent.development.wheel_feature_patch import (
    WHEEL_FEATURE_PATCH_ALLOWED_PATHS,
    allocate_wheel_feature_patch_artifact_dir,
    attach_wheel_feature_artifact_metadata,
    create_wheel_feature_patch_provider,
    prepare_wheel_feature_patch,
    wheel_feature_diagnostics_path,
    wheel_feature_patch_review_base,
)


def default_approve(question: str) -> bool:
    return read_patch_approval(question)


def _append_line_review_patch(repo_root: Path) -> str:
    rel = WHEEL_FEATURE_PATCH_ALLOWED_PATHS[0]
    line_count = len((repo_root / rel).read_text(encoding="utf-8").splitlines())
    return (
        f"diff --git a/{rel} b/{rel}\n"
        f"--- a/{rel}\n"
        f"+++ b/{rel}\n"
        f"@@ -{line_count},0 +{line_count},1 @@\n"
        "+# experiment-20b-patch-review\n"
    )


async def run_demo(
    *,
    repo_root: Path,
    review_dir: Path | None = None,
    review_base: Path | None = None,
    live: bool,
    estimate_only: bool,
    approve: Callable[[str], bool],
    json_mode: bool,
    simulated_patch_text: str | None = None,
) -> dict[str, Any]:
    artifact_run_id: str | None = None
    base = review_base if review_base is not None else wheel_feature_patch_review_base(repo_root)
    if review_dir is None:
        review_dir, artifact_run_id = allocate_wheel_feature_patch_artifact_dir(base)
    provider = None
    diagnostics_path = wheel_feature_diagnostics_path(review_dir)
    if not estimate_only:
        if live:
            provider = create_wheel_feature_patch_provider(
                repo_root,
                approve,
                live=True,
                diagnostics_path=diagnostics_path,
            )
        else:
            ledger = review_dir / "simulated_ledger.db"
            patch_text = (
                simulated_patch_text
                if simulated_patch_text is not None
                else _append_line_review_patch(repo_root)
            )
            provider = create_wheel_feature_patch_provider(
                repo_root,
                approve,
                simulated_ledger_path=ledger,
                simulated_patch_text=patch_text,
                diagnostics_path=diagnostics_path,
            )
    report = await prepare_wheel_feature_patch(
        review_dir,
        repo_root=repo_root,
        project_root=repo_root,
        approve=approve,
        live=live,
        estimate_only=estimate_only,
        provider=provider,
    )
    return attach_wheel_feature_artifact_metadata(
        report,
        review_dir=review_dir,
        artifact_run_id=artifact_run_id,
        review_base=base,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Wheel 20B feature patch preparation")
    parser.add_argument("--estimate", action="store_true", help="Cost estimate only; no model call")
    parser.add_argument("--live", action="store_true", help="Use live OpenAI gateway (requires approval)")
    parser.add_argument("--json", action="store_true", help="Write JSON report to stdout")
    parser.add_argument(
        "--review-base",
        type=Path,
        default=None,
        help="Base directory; each run writes under review-base/runs/<run-id>/ (default: output/feature_patch_review)",
    )
    parser.add_argument(
        "--review-dir",
        type=Path,
        default=None,
        help="Exact artifact directory (tests only); default allocates a new run directory",
    )
    args = parser.parse_args()
    review_base = args.review_base or wheel_feature_patch_review_base(REPO_ROOT)

    document = asyncio.run(
        run_demo(
            repo_root=REPO_ROOT,
            review_dir=args.review_dir,
            review_base=review_base,
            live=args.live,
            estimate_only=args.estimate,
            approve=default_approve,
            json_mode=args.json,
        ),
    )

    if args.json or args.estimate:
        print(json.dumps(document, indent=2))
    elif args.estimate:
        print(f"Estimate ({document['billing_mode']}): max ${document['estimate'].get('estimated_maximum_cost_usd')}")
    else:
        print(json.dumps(document, indent=2))
    if document.get("status") in {"patch_failed", "patch_declined"}:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())