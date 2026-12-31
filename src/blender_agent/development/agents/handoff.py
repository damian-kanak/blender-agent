"""Read-only PR handoff TaskAgent using the Development Orchestrator inspector."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.development.handoff_prerequisites import verify_handoff_prerequisites
from blender_agent.development.orchestrator_client import fetch_development_status
from blender_agent.development.specifications import validate_development_task
from blender_agent.planning.task_graph import TaskSpec

StatusProvider = Callable[..., dict[str, Any]]

_WORKTREE_BLOCKERS = frozenset({
    "dirty_worktree",
    "worktree_status_unknown",
    "worktree_head_mismatch",
    "multiple_worktrees",
})


class PrHandoffAgent:
    agent_id = "dev-handoff"

    def __init__(
        self,
        repo_root: Path,
        *,
        status_provider: StatusProvider | None = None,
    ):
        self._repo_root = repo_root
        self._status_provider = status_provider or (
            lambda **kwargs: fetch_development_status(repo_root, online=False)
        )

    def supports(self, task: TaskSpec) -> bool:
        return task.kind == "handoff" and task.component == "pr"

    async def execute(self, task: TaskSpec, context: AgentExecutionContext) -> AgentExecutionResult:
        validate_development_task(task)
        require_open_pr = task.specification["require_open_pr"]

        snapshot, worktree_reason = _snapshot_inspector(self._status_provider)
        if worktree_reason is not None:
            return _failed(task, worktree_reason)

        prerequisites = verify_handoff_prerequisites(
            self._repo_root,
            context,
            worktree=snapshot,
        )
        if prerequisites is not None:
            reason, outputs = prerequisites
            return _failed(task, reason, outputs=outputs)

        finish = context.completed["orchestrator_finish"]
        finish_outputs = finish.outputs or {}
        head = snapshot["head"]
        branch = snapshot["branch"]
        pr = snapshot.get("pr") or {}
        issues = list(snapshot.get("issues") or [])

        if require_open_pr:
            pr_error = _validate_open_pr(pr, head=head, branch=branch)
            if pr_error is not None:
                reason, extra = pr_error
                return _failed(task, reason, outputs=extra)

        pr_url = pr.get("url")
        if not isinstance(pr_url, str) or not pr_url.strip():
            return _failed(task, "pr_url_missing", outputs={"pr": pr})

        if pr.get("commit") and pr["commit"] != head:
            return _failed(
                task,
                "pr_commit_mismatch",
                outputs={"head": head, "pr_commit": pr.get("commit")},
            )

        blockers = _collect_blockers(
            issues=issues,
            pr=pr,
            evidence=snapshot.get("evidence") or {},
            finish_blockers=finish_outputs.get("blockers") or [],
        )
        approval_status = _approval_status(finish_outputs, pr)

        return AgentExecutionResult(
            task_id=task.task_id,
            status="success",
            agent_id=self.agent_id,
            reason="handoff_complete",
            outputs={
                "branch": branch,
                "head": head,
                "pr_url": pr_url.strip(),
                "tested_sha": head,
                "pr_number": pr.get("number"),
                "approval_status": approval_status,
                "blockers": blockers,
                "run_id": context.run_id,
                "verification": {
                    "handoff_complete": len(blockers) == 0,
                },
            },
        )


def _validate_open_pr(
    pr: dict[str, Any],
    *,
    head: str,
    branch: str,
) -> tuple[str, dict[str, Any]] | None:
    status = pr.get("status")
    if status in {"none", "detached"}:
        return "matching_open_pr_required", {"pr_status": status}
    if status not in {"open", "not_checked"}:
        return "open_pr_required", {"pr_status": status}
    if status == "open":
        if pr.get("matches_head") is False:
            return "pr_head_mismatch", {"head": head, "pr_commit": pr.get("commit")}
        if pr.get("draft"):
            return "open_pr_required", {"draft": True}
        if pr.get("base") not in (None, "main"):
            return "open_pr_required", {"base": pr.get("base")}
        if isinstance(pr.get("commit"), str) and pr["commit"] != head:
            return "pr_commit_mismatch", {"head": head, "pr_commit": pr.get("commit")}
    return None


def _approval_status(finish_outputs: dict[str, Any], pr: dict[str, Any]) -> dict[str, Any]:
    return {
        "finish_status": finish_outputs.get("finish_status"),
        "approval_required": finish_outputs.get("approval_required"),
        "merge_by": finish_outputs.get("merge_by"),
        "pr_review": pr.get("review"),
        "pr_state": pr.get("status"),
    }


def _collect_blockers(
    *,
    issues: list[str],
    pr: dict[str, Any],
    evidence: dict[str, Any],
    finish_blockers: list[Any],
) -> list[str]:
    blockers = [str(item) for item in finish_blockers if item]
    for issue in issues:
        if issue not in blockers:
            blockers.append(issue)
    if pr.get("review") == "CHANGES_REQUESTED":
        blockers.append("changes_requested")
    if pr.get("status") == "unavailable":
        blockers.append("pr_unavailable")
    for kind in ("tests", "acceptance", "pr_evidence"):
        record = evidence.get(kind) or {}
        status = record.get("status")
        if status not in (None, "current"):
            blockers.append(f"{kind}_{status}")
        elif record.get("result") not in (None, "passed"):
            blockers.append(f"{kind}_{record.get('result')}")
    return blockers


def _snapshot_inspector(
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
    return {
        "branch": branch,
        "head": head,
        "pr": state.get("pr") or {},
        "issues": list(state.get("issues") or []),
        "evidence": state.get("evidence") or {},
    }, None


def _failed(
    task: TaskSpec,
    reason: str,
    *,
    outputs: dict[str, Any] | None = None,
) -> AgentExecutionResult:
    return AgentExecutionResult(
        task_id=task.task_id,
        status="failed",
        agent_id=PrHandoffAgent.agent_id,
        reason=reason,
        outputs=outputs or {},
    )