"""Acceptance evidence TaskAgent using checklist criteria and orchestrator evidence format."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.development.acceptance_observations import validate_acceptance_observations
from blender_agent.development.acceptance_prerequisites import verify_acceptance_prerequisites
from blender_agent.development.checklist import verify_checklist_ancestry
from blender_agent.development.evidence import verify_recorded_acceptance, write_acceptance_evidence
from blender_agent.development.orchestrator_client import fetch_development_status
from blender_agent.development.specifications import DevelopmentError, validate_development_task
from blender_agent.planning.task_graph import TaskSpec

StatusProvider = Callable[..., dict[str, Any]]
ObservationProvider = Callable[[TaskSpec, AgentExecutionContext], Any]
MainResolver = Callable[[Path], str]

_WORKTREE_BLOCKERS = frozenset({
    "dirty_worktree",
    "worktree_status_unknown",
    "worktree_head_mismatch",
    "multiple_worktrees",
})


class RecordAcceptanceAgent:
    agent_id = "dev-acceptance-writer"

    def __init__(
        self,
        repo_root: Path,
        *,
        status_provider: StatusProvider | None = None,
        checklist_verifier: Callable[..., dict[str, Any]] | None = None,
        main_resolver: MainResolver | None = None,
        observation_provider: ObservationProvider | None = None,
    ):
        self._repo_root = repo_root
        self._status_provider = status_provider or (
            lambda **kwargs: fetch_development_status(repo_root, online=False)
        )
        self._checklist_verifier = checklist_verifier or verify_checklist_ancestry
        self._main_resolver = main_resolver or self._default_main_ref
        self._observation_provider = observation_provider or _missing_observation_provider

    def supports(self, task: TaskSpec) -> bool:
        return task.kind == "verify" and task.component == "acceptance"

    async def execute(self, task: TaskSpec, context: AgentExecutionContext) -> AgentExecutionResult:
        validate_development_task(task)
        checklist_path = task.specification["checklist_path"]
        evidence_path = task.specification["evidence_path"]

        before, worktree_reason = _snapshot_repo(self._status_provider)
        if worktree_reason is not None:
            return _failed(task, worktree_reason)

        prerequisites = verify_acceptance_prerequisites(
            self._repo_root,
            context,
            worktree=before,
        )
        if prerequisites is not None:
            reason, outputs = prerequisites
            return _failed(task, reason, outputs=outputs)

        branch = before["branch"]
        head = before["head"]

        try:
            main = self._main_resolver(self._repo_root)
            checklist = self._checklist_verifier(
                self._repo_root,
                branch=branch,
                head=head,
                main=main,
                expected_path=checklist_path,
                require_implementation=True,
            )
        except DevelopmentError as error:
            return _failed(task, str(error))

        criteria_names = list(checklist["criteria"])
        try:
            observed = self._observation_provider(task, context)
        except DevelopmentError as error:
            return _failed(task, str(error))

        criteria_record, observation_reason = validate_acceptance_observations(
            criteria_names,
            head,
            observed,
        )
        if observation_reason is not None:
            return _failed(task, observation_reason, outputs={"criteria": criteria_names})

        try:
            write_acceptance_evidence(
                self._repo_root,
                head=head,
                criteria=criteria_record,
                evidence_path=evidence_path,
            )
            recorded = verify_recorded_acceptance(
                self._repo_root,
                head=head,
                criteria=criteria_names,
            )
        except DevelopmentError as error:
            return _failed(task, str(error))

        after, worktree_reason = _snapshot_repo(self._status_provider)
        if worktree_reason is not None:
            return _failed(task, worktree_reason)
        if after["head"] != head or after["branch"] != branch:
            return _failed(task, "checkout_changed")

        acceptance_evidence = after.get("acceptance_evidence") or {}
        if acceptance_evidence.get("status") != "current":
            return _failed(task, f"acceptance_{acceptance_evidence.get('status', 'missing')}")
        if acceptance_evidence.get("result") != "passed":
            return _failed(task, f"acceptance_{acceptance_evidence.get('result', 'not_passed')}")

        return AgentExecutionResult(
            task_id=task.task_id,
            status="success",
            agent_id=self.agent_id,
            reason="acceptance_recorded",
            outputs={
                "branch": branch,
                "head": head,
                "acceptance_commit": recorded["acceptance_commit"],
                "criteria": recorded["criteria"],
                "run_id": context.run_id,
                "verification": {
                    "acceptance_recorded": True,
                },
            },
        )

    @staticmethod
    def _default_main_ref(repo_root: Path) -> str:
        import subprocess

        return subprocess.check_output(
            ["git", "rev-parse", "origin/main"],
            cwd=repo_root,
            text=True,
        ).strip()


def _missing_observation_provider(task: TaskSpec, context: AgentExecutionContext) -> Any:
    raise DevelopmentError("observation_provider_required")


def _snapshot_repo(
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
    evidence = state.get("evidence") or {}
    return {
        "branch": branch,
        "head": head,
        "tests_evidence": evidence.get("tests") or {},
        "acceptance_evidence": evidence.get("acceptance") or {},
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
        agent_id=RecordAcceptanceAgent.agent_id,
        reason=reason,
        outputs=outputs or {},
    )