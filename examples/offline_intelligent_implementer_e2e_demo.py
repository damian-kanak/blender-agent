"""Experiment 20A A4 offline coordination: model patch provider through the eight-agent workflow.

Runs the same disposable-repository demo as ``offline_development_e2e_demo`` but wires
``ModelPatchProvider`` into ``run_full_development_coordination``. The predefined patch
provider remains available for tasks without ``source_files``; this demo selects the model
path by passing ``model_implement_source_files``.

Manual verification (successful implement → commit → tests → handoff):

    uv run python examples/offline_intelligent_implementer_e2e_demo.py --json

Manual verification (rejected model patch blocks dependent stages):

    uv run python examples/offline_intelligent_implementer_e2e_demo.py --json --reject-patch
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from blender_agent.coordination.models import CoordinationRunReport
from blender_agent.development.coordination import (
    extract_simulated_patch_billing,
    intelligent_implement_workflow_execution_metadata,
    run_full_development_coordination,
    verify_full_coordination_continuity,
)
from blender_agent.development.offline_model_harness import create_disposable_model_patch_provider
from blender_agent.development.specifications import DevelopmentError

from examples.offline_development_e2e_demo import (
    DEMO_BRANCH as PREDEFINED_DEMO_BRANCH,
    app_patch,
    create_disposable_coordination_repo,
    finish_with_synced_remote,
    isolated_demo_environment,
    load_acceptance_file,
    task_outcomes_summary,
    test_results_summary,
)

DEMO_BRANCH = "experiment-20a-offline-e2e"
MODEL_SOURCE_FILES = ("src/app.py",)


def invalid_model_patch() -> str:
    return "not a unified diff"


def _unexpected_predefined_patch(_task, _context) -> str:
    raise DevelopmentError("predefined_patch_not_used_for_model_implement_task")


def coordination_run_kwargs(
    repo_root: Path,
    *,
    run_id: str,
    reject_patch: bool = False,
) -> dict[str, Any]:
    ledger_path = repo_root / "output" / "simulated_patch_ledger.json"
    patch_text = invalid_model_patch() if reject_patch else app_patch()
    model_provider, ledger = create_disposable_model_patch_provider(
        ledger_path,
        patch_text=patch_text,
    )
    return {
        "run_id": run_id,
        "repo_root": repo_root,
        "branch": DEMO_BRANCH,
        "patch_provider": _unexpected_predefined_patch,
        "model_patch_provider": model_provider,
        "model_implement_source_files": MODEL_SOURCE_FILES,
        "finish_provider": finish_with_synced_remote,
        "_ledger": ledger,
    }


def build_json_report(
    report: CoordinationRunReport,
    repo_root: Path,
    *,
    reject_patch: bool = False,
) -> dict[str, Any]:
    continuity = verify_full_coordination_continuity(
        report,
        expected_branch=DEMO_BRANCH,
        simulated_github_pr=True,
    ) if report.status == "success" else {}
    patch_billing = extract_simulated_patch_billing(report)
    payload: dict[str, Any] = {
        "status": report.status,
        "run_id": report.run_id,
        "execution_order": list(report.execution_order),
        "task_outcomes": task_outcomes_summary(report),
        "commit_continuity": continuity,
        "test_results": test_results_summary(report),
        "acceptance": load_acceptance_file(repo_root),
        "patch_billing": patch_billing,
        "workflow": intelligent_implement_workflow_execution_metadata(simulated_github_pr=True),
        "demo": {
            "branch": DEMO_BRANCH,
            "implement_source_files": list(MODEL_SOURCE_FILES),
            "reject_patch_scenario": reject_patch,
            "predefined_demo_branch_reference": PREDEFINED_DEMO_BRANCH,
        },
    }
    if report.status == "success":
        payload["pr_handoff"] = {
            "handoff_complete": continuity.get("handoff_complete"),
            "pr_url": continuity.get("pr_url"),
            "pr_number": continuity.get("pr_number"),
            "finish_status": continuity.get("finish_status"),
            "handoff_blockers": continuity.get("handoff_blockers"),
        }
    return payload


def run_full_workflow(
    repo_root: Path,
    *,
    run_id: str = "offline-model-e2e",
    reject_patch: bool = False,
) -> CoordinationRunReport:
    kwargs = coordination_run_kwargs(repo_root, run_id=run_id, reject_patch=reject_patch)
    kwargs.pop("_ledger", None)
    return asyncio.run(run_full_development_coordination(**kwargs))


def run_demo(
    *,
    workspace: Path | None = None,
    reject_patch: bool = False,
    write_report: Path | None = None,
) -> dict[str, Any]:
    if workspace is None:
        parent = Path(tempfile.mkdtemp(prefix="offline-model-e2e-"))
    else:
        parent = workspace.resolve()
        parent.mkdir(parents=True, exist_ok=True)
        if (parent / "project").exists() or (parent / "origin").exists():
            raise SystemExit(f"refusing to overwrite existing workspace: {parent}")

    gh_bin = parent / "bin"
    with isolated_demo_environment(gh_bin_dir=gh_bin):
        repo_root = create_disposable_coordination_repo(parent, branch=DEMO_BRANCH)
        report = run_full_workflow(repo_root, reject_patch=reject_patch)
        expected_status = "failed" if reject_patch else "success"
        if report.status != expected_status:
            raise SystemExit(f"workflow status {report.status!r}, expected {expected_status!r}")

        document = build_json_report(report, repo_root, reject_patch=reject_patch)
        if write_report is not None:
            write_report.parent.mkdir(parents=True, exist_ok=True)
            write_report.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        repo_report = repo_root / "output" / "offline_intelligent_implementer_e2e_report.json"
        repo_report.parent.mkdir(parents=True, exist_ok=True)
        repo_report.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return document


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true", help="Print JSON report only")
    parser.add_argument(
        "--reject-patch",
        action="store_true",
        help="Use an invalid mocked model diff; expect failed workflow and skipped downstream stages",
    )
    parser.add_argument("--repo", type=Path, help="Parent directory for a persistent disposable workspace")
    parser.add_argument("--write-report", type=Path, help="Also write the JSON report to this path")
    args = parser.parse_args(argv)

    run = lambda: run_demo(
        workspace=args.repo,
        reject_patch=args.reject_patch,
        write_report=args.write_report,
    )
    if args.json:
        with redirect_stdout(io.StringIO()):
            document = run()
        print(json.dumps(document, separators=(",", ":"), sort_keys=True))
    else:
        document = run()
        print(json.dumps(document, indent=2, sort_keys=True))

    if args.reject_patch:
        return 0 if document["status"] == "failed" else 1
    return 0 if document.get("status") == "success" else 1


if __name__ == "__main__":
    sys.exit(main())