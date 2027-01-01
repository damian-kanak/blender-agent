"""Experiment 20A: model patch provider through the eight-agent development workflow.

Offline mode (default) uses a mocked gateway. Optional ``--live`` uses OpenAI through
``ModelGateway`` with verified pricing, a bounded cost estimate, and explicit approval
before a single billed patch-generation request. GitHub PR metadata stays simulated in
all modes.

Manual verification (offline success):

    uv run python examples/offline_intelligent_implementer_e2e_demo.py --json

Manual verification (rejected mock patch blocks downstream stages):

    uv run python examples/offline_intelligent_implementer_e2e_demo.py --json --reject-patch

Bounded live cost estimate (no API call):

    uv run python examples/offline_intelligent_implementer_e2e_demo.py --live --estimate

Live implementation demonstration (one billed request after approval):

    uv run python examples/offline_intelligent_implementer_e2e_demo.py --live --json
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
import tempfile
from collections.abc import Callable
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from blender_agent.coordination.models import CoordinationRunReport
from blender_agent.development.coordination import (
    extract_patch_billing,
    intelligent_implement_workflow_execution_metadata,
    run_full_development_coordination,
    verify_full_coordination_continuity,
)
from blender_agent.development.live_implement_harness import (
    LIVE_IMPLEMENT_ALLOWED_PATHS,
    LIVE_IMPLEMENT_EXPECTED_PRINT_LITERAL,
    LIVE_IMPLEMENT_TASK_INSTRUCTION,
    SYNTHETIC_DEMO_APP_SOURCE,
    bounded_live_implement_patch_estimate,
    create_live_model_patch_provider,
    offline_simulated_patch_estimate,
    shared_spending_ledger_path,
)
from blender_agent.development.model_patch_diagnostics import DEMO_DIAGNOSTICS_FILENAME
from blender_agent.development.offline_model_harness import create_disposable_model_patch_provider
from blender_agent.development.patch_approval import read_patch_approval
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


def default_approve(question: str) -> bool:
    return read_patch_approval(question)


def demo_diagnostics_path(repo_root: Path) -> Path:
    return repo_root / "output" / DEMO_DIAGNOSTICS_FILENAME


def load_patch_diagnostics(repo_root: Path) -> dict[str, Any] | None:
    path = demo_diagnostics_path(repo_root)
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def patch_provider_mode(*, live: bool) -> str:
    return "live_model_gateway" if live else "simulated_model_gateway"


def live_coordination_task_kwargs() -> dict[str, Any]:
    return {
        "model_implement_instruction": LIVE_IMPLEMENT_TASK_INSTRUCTION,
        "model_implement_allowed_paths": LIVE_IMPLEMENT_ALLOWED_PATHS,
        "model_validate_print_literal": LIVE_IMPLEMENT_EXPECTED_PRINT_LITERAL,
    }


def coordination_run_kwargs(
    repo_root: Path,
    *,
    run_id: str,
    reject_patch: bool = False,
    live: bool = False,
    approve: Callable[[str], bool] | None = None,
) -> dict[str, Any]:
    if reject_patch and live:
        raise SystemExit("--reject-patch cannot be combined with --live")
    diagnostics_path = demo_diagnostics_path(repo_root)
    if live:
        model_provider, ledger = create_live_model_patch_provider(
            project_root=REPO_ROOT,
            approve=approve or default_approve,
            diagnostics_path=diagnostics_path,
        )
    else:
        ledger_path = repo_root / "output" / "simulated_patch_ledger.json"
        patch_text = invalid_model_patch() if reject_patch else app_patch()
        model_provider, ledger = create_disposable_model_patch_provider(
            ledger_path,
            patch_text=patch_text,
            approve=approve,
            diagnostics_path=diagnostics_path,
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
        "_live": live,
        **(live_coordination_task_kwargs() if live else {}),
    }


def build_json_report(
    report: CoordinationRunReport,
    repo_root: Path,
    *,
    reject_patch: bool = False,
    live: bool = False,
    cost_estimate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    mode = patch_provider_mode(live=live)
    continuity = (
        verify_full_coordination_continuity(
            report,
            expected_branch=DEMO_BRANCH,
            simulated_github_pr=True,
        )
        if report.status == "success"
        else {}
    )
    patch_billing = extract_patch_billing(report, patch_provider_mode=mode)
    workflow_succeeded = report.status == "success"
    payload: dict[str, Any] = {
        "status": report.status,
        "run_id": report.run_id,
        "execution_order": list(report.execution_order),
        "task_outcomes": task_outcomes_summary(report),
        "commit_continuity": continuity,
        "test_results": test_results_summary(report),
        "acceptance": load_acceptance_file(repo_root),
        "patch_billing": patch_billing,
        "patch_diagnostics": load_patch_diagnostics(repo_root),
        "cost_estimate": cost_estimate,
        "workflow": intelligent_implement_workflow_execution_metadata(
            simulated_github_pr=True,
            patch_provider_mode=mode,
            workflow_succeeded=workflow_succeeded,
        ),
        "demo": {
            "branch": DEMO_BRANCH,
            "implement_source_files": list(MODEL_SOURCE_FILES),
            "task_instruction": LIVE_IMPLEMENT_TASK_INSTRUCTION if live else None,
            "reject_patch_scenario": reject_patch,
            "live_model": live,
            "synthetic_source": True,
            "shared_ledger_path": str(shared_spending_ledger_path(project_root=REPO_ROOT)) if live else None,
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
    live: bool = False,
    approve: Callable[[str], bool] | None = None,
) -> CoordinationRunReport:
    kwargs = coordination_run_kwargs(
        repo_root,
        run_id=run_id,
        reject_patch=reject_patch,
        live=live,
        approve=approve,
    )
    kwargs.pop("_ledger", None)
    kwargs.pop("_live", None)
    return asyncio.run(run_full_development_coordination(**kwargs))


def build_cost_estimate(
    repo_root: Path,
    *,
    live: bool,
    config_loader: Callable[[], dict[str, str]] | None = None,
) -> dict[str, Any]:
    if live:
        return bounded_live_implement_patch_estimate(
            repo_root,
            project_root=REPO_ROOT,
            source_files=MODEL_SOURCE_FILES,
            task_instruction=LIVE_IMPLEMENT_TASK_INSTRUCTION,
            config_loader=config_loader,
        )
    return offline_simulated_patch_estimate()


def write_demo_reports(
    document: dict[str, Any],
    repo_root: Path,
    *,
    write_report: Path | None = None,
) -> None:
    if write_report is not None:
        write_report.parent.mkdir(parents=True, exist_ok=True)
        write_report.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    repo_report = repo_root / "output" / "offline_intelligent_implementer_e2e_report.json"
    repo_report.parent.mkdir(parents=True, exist_ok=True)
    repo_report.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def run_demo(
    *,
    workspace: Path | None = None,
    reject_patch: bool = False,
    live: bool = False,
    estimate_only: bool = False,
    approve: Callable[[str], bool] | None = None,
    config_loader: Callable[[], dict[str, str]] | None = None,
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
        repo_root = create_disposable_coordination_repo(
            parent,
            branch=DEMO_BRANCH,
            app_source=SYNTHETIC_DEMO_APP_SOURCE,
        )
        cost_estimate = build_cost_estimate(repo_root, live=live, config_loader=config_loader)
        if estimate_only:
            return {
                "status": "estimate_only",
                "cost_estimate": cost_estimate,
                "demo": {
                    "branch": DEMO_BRANCH,
                    "live_model": live,
                    "max_model_requests": cost_estimate.get("max_model_requests", 1),
                },
            }

        report = run_full_workflow(
            repo_root,
            reject_patch=reject_patch,
            live=live,
            approve=approve,
        )
        document = build_json_report(
            report,
            repo_root,
            reject_patch=reject_patch,
            live=live,
            cost_estimate=cost_estimate,
        )
        write_demo_reports(document, repo_root, write_report=write_report)

        if reject_patch and report.status != "failed":
            raise SystemExit(f"workflow status {report.status!r}, expected 'failed'")
        if not reject_patch and not live and report.status != "success":
            raise SystemExit(f"workflow status {report.status!r}, expected 'success'")
        return document


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true", help="Print JSON report only")
    parser.add_argument("--estimate", action="store_true", help="Print bounded cost estimate without running workflow")
    parser.add_argument(
        "--live",
        action="store_true",
        help="Use live OpenAI via ModelGateway (one request; explicit approval required)",
    )
    parser.add_argument(
        "--reject-patch",
        action="store_true",
        help="Offline only: invalid mocked diff; expect failed workflow and skipped downstream stages",
    )
    parser.add_argument("--repo", type=Path, help="Parent directory for a persistent disposable workspace")
    parser.add_argument("--write-report", type=Path, help="Also write the JSON report to this path")
    args = parser.parse_args(argv)

    def execute() -> dict[str, Any]:
        return run_demo(
            workspace=args.repo,
            reject_patch=args.reject_patch,
            live=args.live,
            estimate_only=args.estimate,
            write_report=args.write_report,
        )

    if args.json or args.estimate:
        with redirect_stdout(io.StringIO()):
            document = execute()
        print(json.dumps(document, separators=(",", ":"), sort_keys=True))
    else:
        document = execute()
        print(json.dumps(document, indent=2, sort_keys=True))

    if args.estimate:
        return 0
    if args.reject_patch:
        return 0 if document["status"] == "failed" else 1
    return 0 if document.get("status") == "success" else 1


if __name__ == "__main__":
    sys.exit(main())