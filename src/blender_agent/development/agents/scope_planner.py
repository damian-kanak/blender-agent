"""Scope planner TaskAgent validating the frozen standard development workflow."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.coordination.recovery import build_plan_fingerprint
from blender_agent.development.plan import validate_development_plan
from blender_agent.development.providers import STANDARD_DEV_PLAN_ID, standard_development_workflow_plan
from blender_agent.development.specifications import DevelopmentError, validate_development_task
from blender_agent.development.worktree_continuity import verify_prior_stage_continuity
from blender_agent.planning.task_graph import TaskSpec

PlanProvider = Callable[[str], list[TaskSpec]]


class ScopePlannerAgent:
    agent_id = "dev-scope-planner"

    def __init__(
        self,
        *,
        plan_provider: PlanProvider | None = None,
        repo_root: Path | None = None,
    ):
        self._plan_provider = plan_provider or standard_development_workflow_plan
        self._repo_root = repo_root

    def supports(self, task: TaskSpec) -> bool:
        return task.kind == "plan" and task.component == "scope"

    async def execute(self, task: TaskSpec, context: AgentExecutionContext) -> AgentExecutionResult:
        validate_development_task(task)
        expected_plan_id = task.specification["plan_id"]
        max_tasks = task.specification["max_tasks"]

        setup = context.completed.get("branch_setup")
        if setup is None:
            return _failed(task, "branch_setup_required")
        if setup.status != "success" or setup.agent_id != "dev-branch-setup":
            return _failed(task, "branch_setup_not_verified", outputs={"branch_setup_status": setup.status})

        branch = setup.outputs.get("branch")
        if not isinstance(branch, str) or not branch:
            return _failed(task, "branch_setup_outputs_invalid")

        if self._repo_root is not None:
            continuity = verify_prior_stage_continuity(
                self._repo_root,
                context,
                "branch_setup",
                prior_agent_id="dev-branch-setup",
                head_keys=("head",),
            )
            if continuity is not None:
                reason, outputs = continuity
                return _failed(task, reason, outputs=outputs)

        if expected_plan_id != STANDARD_DEV_PLAN_ID:
            return _failed(task, "plan_id_mismatch", outputs={"expected": expected_plan_id})

        try:
            planned = self._plan_provider(branch)
            ordered = validate_development_plan(planned)
        except DevelopmentError as error:
            return _failed(task, str(error))

        if len(ordered) > max_tasks:
            return _failed(
                task,
                "plan_task_limit_exceeded",
                outputs={"task_count": len(ordered), "max_tasks": max_tasks},
            )

        fingerprint = build_plan_fingerprint(ordered)
        return AgentExecutionResult(
            task_id=task.task_id,
            status="success",
            agent_id=self.agent_id,
            reason="plan_validated",
            outputs={
                "branch": branch,
                "head": setup.outputs.get("head"),
                "plan_id": STANDARD_DEV_PLAN_ID,
                "task_ids": [row.task_id for row in ordered],
                "plan_fingerprint": fingerprint,
                "run_id": context.run_id,
                "verification": {
                    "plan_fingerprint": True,
                    "worktree_continuity": self._repo_root is not None,
                },
            },
        )


def _failed(
    task: TaskSpec,
    reason: str,
    *,
    outputs: dict[str, Any] | None = None,
) -> AgentExecutionResult:
    return AgentExecutionResult(
        task_id=task.task_id,
        status="failed",
        agent_id=ScopePlannerAgent.agent_id,
        reason=reason,
        outputs=outputs or {},
    )