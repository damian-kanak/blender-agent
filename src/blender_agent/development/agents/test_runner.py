"""Test runner TaskAgent invoking Development Orchestrator regression test."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.development.orchestrator_client import fetch_development_status
from blender_agent.development.providers import COMMIT_TASK_ID
from blender_agent.development.specifications import validate_development_task
from blender_agent.development.worktree_continuity import verify_prior_stage_continuity
from blender_agent.planning.task_graph import TaskSpec

StatusProvider = Callable[..., dict[str, Any]]
TestProvider = Callable[[Path], dict[str, Any]]

_WORKTREE_BLOCKERS = frozenset({
    "dirty_worktree",
    "worktree_status_unknown",
    "worktree_head_mismatch",
    "multiple_worktrees",
})


class RunTestsAgent:
    agent_id = "dev-test-runner"

    def __init__(
        self,
        repo_root: Path,
        *,
        status_provider: StatusProvider | None = None,
        test_provider: TestProvider | None = None,
    ):
        self._repo_root = repo_root
        self._status_provider = status_provider or (
            lambda **kwargs: fetch_development_status(repo_root, online=False)
        )
        self._test_provider = test_provider or _default_test_provider

    def supports(self, task: TaskSpec) -> bool:
        return task.kind == "verify" and task.component == "tests"

    async def execute(self, task: TaskSpec, context: AgentExecutionContext) -> AgentExecutionResult:
        validate_development_task(task)
        if task.specification["orchestrator_command"] != "test":
            return _failed(task, "unsupported_orchestrator_command")

        before, worktree_reason = _snapshot_worktree(self._status_provider)
        if worktree_reason is not None:
            return _failed(task, worktree_reason)

        branch_before = before["branch"]
        head_before = before["head"]

        continuity = verify_prior_stage_continuity(
            self._repo_root,
            context,
            COMMIT_TASK_ID,
            prior_agent_id="dev-commit",
            head_keys=("commit", "head"),
            worktree=before,
        )
        if continuity is not None:
            reason, outputs = continuity
            return _failed(task, reason, outputs=outputs)

        try:
            test_report = self._test_provider(self._repo_root)
        except RuntimeError as error:
            return _failed(task, str(error))

        if test_report.get("status") != "ok":
            reason = test_report.get("reason") or "tests_failed"
            details = test_report.get("details") or {}
            return _failed(
                task,
                reason,
                outputs={
                    "exit_code": details.get("exit_code"),
                    "pytest_summary": details.get("summary"),
                },
            )

        details = test_report.get("details") or {}
        if details.get("result") != "passed" or details.get("exit_code", 1) != 0:
            return _failed(
                task,
                "tests_failed",
                outputs={
                    "exit_code": details.get("exit_code"),
                    "pytest_summary": details.get("summary"),
                },
            )

        after, worktree_reason = _snapshot_worktree(self._status_provider)
        if worktree_reason is not None:
            return _failed(task, worktree_reason)

        if after["branch"] != branch_before:
            return _failed(task, "branch_changed", outputs={"before": branch_before, "after": after["branch"]})
        if after["head"] != head_before:
            return _failed(task, "head_changed", outputs={"before": head_before, "after": after["head"]})

        tests_evidence = after.get("tests_evidence") or {}
        evidence_status = tests_evidence.get("status")
        if evidence_status != "current":
            return _failed(task, f"tests_{evidence_status or 'missing'}")
        if tests_evidence.get("result") != "passed":
            return _failed(task, f"tests_{tests_evidence.get('result', 'not_passed')}")

        return AgentExecutionResult(
            task_id=task.task_id,
            status="success",
            agent_id=self.agent_id,
            reason="tests_passed",
            outputs={
                "branch": after["branch"],
                "head": after["head"],
                "exit_code": details.get("exit_code", 0),
                "pytest_summary": details.get("summary"),
                "tests_evidence_commit": tests_evidence.get("commit"),
                "run_id": context.run_id,
                "verification": {
                    "tests_passed": True,
                    "tests_evidence_current": True,
                },
            },
        )


def _snapshot_worktree(
    status_provider: StatusProvider,
) -> tuple[dict[str, Any] | None, str | None]:
    try:
        report = status_provider(online=False)
    except RuntimeError:
        return None, "development_status_failed"
    if report.get("status") != "ok":
        return None, report.get("reason") or "development_status_not_ok"
    state = report.get("after") or {}
    dirty = state.get("dirty")
    if dirty is None:
        return None, "worktree_status_unknown"
    if dirty:
        return None, "dirty_worktree"
    for issue in state.get("issues") or []:
        if issue in _WORKTREE_BLOCKERS:
            return None, issue
    branch = state.get("branch")
    head = state.get("commit")
    if not isinstance(branch, str) or not branch:
        return None, "missing_branch"
    if not isinstance(head, str) or not head:
        return None, "missing_head_commit"
    evidence = (state.get("evidence") or {}).get("tests") or {}
    return {
        "branch": branch,
        "head": head,
        "tests_evidence": evidence,
    }, None


def _default_test_provider(repo_root: Path) -> dict[str, Any]:
    import json
    import subprocess
    import sys

    completed = subprocess.run(
        [sys.executable, "tools/development.py", "test"],
        cwd=repo_root,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        check=False,
    )
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError(
            f"development_test_invalid_output:{completed.returncode}:{completed.stdout.strip()[:200]}",
        ) from error


def _failed(
    task: TaskSpec,
    reason: str,
    *,
    outputs: dict[str, Any] | None = None,
) -> AgentExecutionResult:
    return AgentExecutionResult(
        task_id=task.task_id,
        status="failed",
        agent_id=RunTestsAgent.agent_id,
        reason=reason,
        outputs=outputs or {},
    )