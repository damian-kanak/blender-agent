"""C7 offline end-to-end eight-agent development workflow in a disposable Git repository.

Runs branch setup through PR handoff with a fixture patch (hello→world), optional
checkpoint interrupt/resume after ``scope_plan``, and JSON reporting. Uses a local
``gh`` stub for simulated PR metadata (no GitHub API calls).

Manual test (full success path):

    python3 examples/offline_development_e2e_demo.py --json

Manual test (success + interrupt/resume demo):

    python3 examples/offline_development_e2e_demo.py --json --with-recovery

Optional persistent disposable repo:

    python3 examples/offline_development_e2e_demo.py --repo /tmp/offline-dev-e2e --json --with-recovery
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable
from unittest.mock import patch

from blender_agent.coordination import coordinator as coordination_coordinator
from blender_agent.coordination.checkpoints import load_checkpoint
from blender_agent.coordination.models import CoordinationRunReport
from blender_agent.development.agents.orchestrator_finish import _default_finish_provider
from blender_agent.development.coordination import (
    FULL_COORDINATION_TASK_IDS,
    full_coordination_tasks,
    full_workflow_execution_metadata,
    run_full_development_coordination,
    verify_full_coordination_continuity,
)
from blender_agent.development.recovery import validate_development_resume

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS = REPO_ROOT / "tools"
DEMO_BRANCH = "experiment-19c-offline-e2e"
SIMULATED_PR_NUMBER = 42
SIMULATED_PR_URL = "https://github.com/example.test/blender-agent/pull/42"
_GIT_ENV_KEYS = (
    "GIT_AUTHOR_NAME",
    "GIT_AUTHOR_EMAIL",
    "GIT_COMMITTER_NAME",
    "GIT_COMMITTER_EMAIL",
    "GIT_CONFIG_GLOBAL",
)
_ISOLATED_ENV_KEYS = (*_GIT_ENV_KEYS, "PATH")


class WorkflowInterrupted(Exception):
    """Raised when the demo simulates a safe interruption after a checkpoint."""


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def _restore_environ(backup: dict[str, str | None]) -> None:
    for key, value in backup.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


@contextmanager
def isolated_demo_environment(*, gh_bin_dir: Path | None = None):
    """Apply disposable-demo Git settings and optional ``gh`` stub; restore on exit."""
    backup = {key: os.environ.get(key) for key in _ISOLATED_ENV_KEYS}
    os.environ["GIT_AUTHOR_NAME"] = "OfflineE2E"
    os.environ["GIT_AUTHOR_EMAIL"] = "offline-e2e@example.org"
    os.environ["GIT_COMMITTER_NAME"] = "OfflineE2E"
    os.environ["GIT_COMMITTER_EMAIL"] = "offline-e2e@example.org"
    os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
    if gh_bin_dir is not None:
        write_simulated_gh_stub(gh_bin_dir)
        os.environ["PATH"] = str(gh_bin_dir) + os.pathsep + os.environ.get("PATH", "")
    try:
        yield
    finally:
        _restore_environ(backup)


def write_simulated_gh_stub(bin_dir: Path) -> None:
    """Write a local ``gh`` stub executable (does not modify ``PATH``)."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    gh = bin_dir / "gh"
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


def sync_origin_branch(repo_root: Path) -> None:
    branch = git(repo_root, "branch", "--show-current")
    git(repo_root, "push", "-q", "-u", "origin", f"refs/heads/{branch}:refs/heads/{branch}")


def finish_with_synced_remote(repo_root: Path) -> dict[str, Any]:
    sync_origin_branch(repo_root)
    return _default_finish_provider(repo_root)


def app_patch() -> str:
    return (
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1 +1 @@\n"
        "-print('hello')\n"
        "+print('world')\n"
    )


def create_disposable_coordination_repo(
    parent: Path,
    *,
    branch: str = DEMO_BRANCH,
    app_source: str | None = None,
) -> Path:
    """Create a miniature experiment repo with bare origin and orchestrator ``tools/`` symlink.

    Call inside :func:`isolated_demo_environment` so Git identity and optional ``gh`` stub apply.
    """
    root = parent / "project"
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-b", "main")
    git(root, "init", "--bare", str(parent / "origin"))
    git(root, "remote", "add", "origin", str(parent / "origin"))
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
    (src / "app.py").write_text(app_source or "print('hello')\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "base")
    git(root, "push", "-u", "origin", "main")
    git(root, "switch", "-c", branch)
    checklist = root / f"docs/acceptance/{branch}.json"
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


def coordination_run_kwargs(
    repo_root: Path,
    checkpoint_dir: Path | None = None,
    *,
    run_id: str,
    resume: bool = False,
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "repo_root": repo_root,
        "branch": DEMO_BRANCH,
        "patch_provider": lambda task, context: app_patch(),
        "finish_provider": finish_with_synced_remote,
        "checkpoint_dir": checkpoint_dir,
        "resume": resume,
    }


def task_outcomes_summary(report: CoordinationRunReport) -> dict[str, dict[str, Any]]:
    summary: dict[str, dict[str, Any]] = {}
    for task_id in FULL_COORDINATION_TASK_IDS:
        outcome = report.outcomes.get(task_id)
        if outcome is None:
            summary[task_id] = {"status": "missing"}
            continue
        entry: dict[str, Any] = {
            "status": outcome.status,
            "reason": outcome.reason,
            "blocked_by": list(outcome.blocked_by),
        }
        if outcome.result is not None:
            entry["agent_status"] = outcome.result.status
            entry["agent_reason"] = outcome.result.reason
        summary[task_id] = entry
    return summary


def test_results_summary(report: CoordinationRunReport) -> dict[str, Any]:
    outcome = report.outcomes.get("run_tests")
    if outcome is None or outcome.result is None:
        return {"status": outcome.status if outcome else "missing"}
    outputs = outcome.result.outputs or {}
    return {
        "status": outcome.status,
        "exit_code": outputs.get("exit_code"),
        "pytest_summary": outputs.get("pytest_summary"),
        "tests_evidence_commit": outputs.get("tests_evidence_commit"),
        "head": outputs.get("head"),
    }


def load_acceptance_file(repo_root: Path) -> dict[str, Any] | None:
    path = repo_root / "output" / "evidence" / "acceptance.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def build_json_report(
    report: CoordinationRunReport,
    repo_root: Path,
    *,
    recovery_demo: dict[str, Any] | None = None,
) -> dict[str, Any]:
    continuity = verify_full_coordination_continuity(
        report,
        expected_branch=DEMO_BRANCH,
        simulated_github_pr=True,
    )
    acceptance = load_acceptance_file(repo_root)
    payload: dict[str, Any] = {
        "status": report.status,
        "run_id": report.run_id,
        "execution_order": list(report.execution_order),
        "task_outcomes": task_outcomes_summary(report),
        "commit_continuity": continuity,
        "test_results": test_results_summary(report),
        "acceptance": acceptance,
        "pr_handoff": {
            "handoff_complete": continuity.get("handoff_complete"),
            "pr_url": continuity.get("pr_url"),
            "pr_number": continuity.get("pr_number"),
            "finish_status": continuity.get("finish_status"),
            "handoff_blockers": continuity.get("handoff_blockers"),
        },
        "workflow": full_workflow_execution_metadata(
            simulated_github_pr=True,
            workflow_succeeded=report.status == "success",
        ),
    }
    if recovery_demo is not None:
        payload["recovery_demo"] = recovery_demo
    return payload


def run_full_workflow(
    repo_root: Path,
    *,
    run_id: str = "offline-e2e-success",
    checkpoint_dir: Path | None = None,
    resume: bool = False,
) -> CoordinationRunReport:
    return asyncio.run(
        run_full_development_coordination(
            **coordination_run_kwargs(
                repo_root,
                checkpoint_dir,
                run_id=run_id,
                resume=resume,
            ),
        )
    )


def interrupt_after_task(event: str, task_id: str) -> Callable[..., None]:
    real_write = coordination_coordinator.write_execution_checkpoint

    def hook(path, report, **kwargs):
        real_write(path, report, **kwargs)
        if kwargs.get("event") == event and kwargs.get("task_id") == task_id:
            raise WorkflowInterrupted()

    return hook


def run_recovery_demo(repo_root: Path, checkpoint_dir: Path) -> dict[str, Any]:
    """Simulate interrupt after scope_plan and resume through handoff."""
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    run_id = "offline-e2e-recovery"
    hook = interrupt_after_task("task_complete", "scope_plan")

    with patch.object(coordination_coordinator, "write_execution_checkpoint", hook):
        try:
            asyncio.run(
                run_full_development_coordination(
                    **coordination_run_kwargs(
                        repo_root,
                        checkpoint_dir,
                        run_id=run_id,
                        resume=False,
                    ),
                )
            )
            raise RuntimeError("recovery demo did not interrupt")
        except WorkflowInterrupted:
            pass

    app_before_resume = (repo_root / "src" / "app.py").read_text(encoding="utf-8")
    saved = load_checkpoint(checkpoint_dir / "checkpoint.json")
    validation_error: str | None = None
    try:
        validate_development_resume(
            checkpoint_dir / "checkpoint.json",
            repo_root=repo_root,
            tasks=full_coordination_tasks(DEMO_BRANCH),
            run_id=run_id,
        )
        validation = "ok"
    except Exception as error:  # pragma: no cover - success path only
        validation = "failed"
        validation_error = type(error).__name__
        raise

    report = run_full_workflow(
        repo_root,
        run_id=run_id,
        checkpoint_dir=checkpoint_dir,
        resume=True,
    )
    continuity = verify_full_coordination_continuity(
        report,
        expected_branch=DEMO_BRANCH,
        simulated_github_pr=True,
    )
    return {
        "interrupt_after": "scope_plan",
        "interrupted": True,
        "app_before_resume": app_before_resume.strip(),
        "checkpoint_event": saved.get("event"),
        "resume_validation": validation,
        "resume_validation_error": validation_error,
        "resumed": True,
        "final_status": report.status,
        "execution_order": list(report.execution_order),
        "handoff_complete": continuity["handoff_complete"],
    }


def run_demo(
    *,
    workspace: Path | None = None,
    with_recovery: bool = False,
    write_report: Path | None = None,
) -> dict[str, Any]:
    if workspace is None:
        parent = Path(tempfile.mkdtemp(prefix="offline-dev-e2e-"))
    else:
        parent = workspace.resolve()
        parent.mkdir(parents=True, exist_ok=True)
        if (parent / "project").exists() or (parent / "origin").exists():
            raise SystemExit(f"refusing to overwrite existing workspace: {parent}")

    gh_bin = parent / "bin"
    recovery_demo: dict[str, Any] | None = None
    with isolated_demo_environment(gh_bin_dir=gh_bin):
        repo_root = create_disposable_coordination_repo(parent)

        report = run_full_workflow(repo_root)
        if report.status != "success":
            raise SystemExit(f"workflow failed: {report.status}")

        if with_recovery:
            recovery_parent = Path(tempfile.mkdtemp(prefix="offline-dev-e2e-recovery-"))
            with isolated_demo_environment(gh_bin_dir=recovery_parent / "bin"):
                recovery_repo = create_disposable_coordination_repo(recovery_parent)
                recovery_demo = run_recovery_demo(
                    recovery_repo,
                    recovery_parent / "checkpoints",
                )
            if recovery_demo["final_status"] != "success":
                raise SystemExit("recovery demo did not complete successfully")

        document = build_json_report(report, repo_root, recovery_demo=recovery_demo)
        if write_report is not None:
            write_report.parent.mkdir(parents=True, exist_ok=True)
            write_report.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        repo_report = repo_root / "output" / "offline_development_e2e_report.json"
        repo_report.parent.mkdir(parents=True, exist_ok=True)
        repo_report.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return document


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true", help="Print JSON report only")
    parser.add_argument("--with-recovery", action="store_true", help="Also run interrupt/resume demo")
    parser.add_argument("--repo", type=Path, help="Parent directory for a persistent disposable workspace")
    parser.add_argument(
        "--write-report",
        type=Path,
        help="Also write the JSON report to this path",
    )
    args = parser.parse_args(argv)

    report = run_demo(
        workspace=args.repo,
        with_recovery=args.with_recovery,
        write_report=args.write_report,
    )
    if args.json:
        print(json.dumps(report, separators=(",", ":"), sort_keys=True))
    else:
        print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report.get("status") == "success" else 1


if __name__ == "__main__":
    sys.exit(main())