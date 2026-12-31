"""Deterministic development workflow plans."""
from __future__ import annotations

from typing import Protocol

from blender_agent.planning.task_graph import TaskSpec

from blender_agent.development.specifications import DevelopmentError

STANDARD_DEV_PLAN_ID = "standard-development-workflow"
IMPLEMENTER_TASK_ID = "implement_change"
COMMIT_TASK_ID = "commit_change"
COMMIT_HEAD_BINDING = f"{IMPLEMENTER_TASK_ID}.head"
COMMIT_FILES_BINDING = f"{IMPLEMENTER_TASK_ID}.files_touched"


class DevelopmentPlanningProvider(Protocol):
    async def decompose(self, branch: str) -> list[TaskSpec]:
        ...


def standard_development_workflow_plan(branch: str) -> list[TaskSpec]:
    checklist = f"docs/acceptance/{branch}.json"
    allowed = ("src/", "tests/", "docs/", "tools/")
    return [
        TaskSpec(
            task_id="branch_setup",
            kind="setup",
            component="branch",
            instruction="Confirm experiment branch and acceptance checklist are in place.",
            dependencies=(),
            specification={
                "branch_name": branch,
                "checklist_path": checklist,
            },
            verification_criteria=("branch_matches", "checklist_present"),
        ),
        TaskSpec(
            task_id="scope_plan",
            kind="plan",
            component="scope",
            instruction="Validate the bounded development task graph for this change.",
            dependencies=("branch_setup",),
            specification={"plan_id": STANDARD_DEV_PLAN_ID, "max_tasks": 8},
            verification_criteria=("plan_fingerprint",),
        ),
        TaskSpec(
            task_id=IMPLEMENTER_TASK_ID,
            kind="implement",
            component="code",
            instruction="Apply the scoped implementation described by the development plan.",
            dependencies=("scope_plan",),
            specification={"allowed_paths": list(allowed), "max_loc_delta": 2000},
            verification_criteria=("changes_within_scope",),
        ),
        TaskSpec(
            task_id=COMMIT_TASK_ID,
            kind="commit",
            component="git",
            instruction="Commit verified implementer-produced files after content fingerprint checks.",
            dependencies=(IMPLEMENTER_TASK_ID,),
            specification={
                "expected_head": COMMIT_HEAD_BINDING,
                "expected_files": [COMMIT_FILES_BINDING],
                "commit_message": "Record verified development changes",
                "implementer_task_id": IMPLEMENTER_TASK_ID,
            },
            verification_criteria=("commit_created", "verified_files_only"),
        ),
        TaskSpec(
            task_id="run_tests",
            kind="verify",
            component="tests",
            instruction="Run full regression via the Development Orchestrator.",
            dependencies=(COMMIT_TASK_ID,),
            specification={"orchestrator_command": "test"},
            verification_criteria=("tests_passed", "tests_evidence_current"),
        ),
        TaskSpec(
            task_id="record_acceptance",
            kind="verify",
            component="acceptance",
            instruction="Record pass/fail results for every predefined acceptance criterion.",
            dependencies=("run_tests",),
            specification={
                "checklist_path": checklist,
                "evidence_path": "output/evidence/acceptance.json",
            },
            verification_criteria=("acceptance_recorded",),
        ),
        TaskSpec(
            task_id="orchestrator_finish",
            kind="orchestrate",
            component="finish",
            instruction="Prepare merge handoff via development.py finish without merging.",
            dependencies=("record_acceptance",),
            specification={"orchestrator_command": "finish"},
            verification_criteria=("finish_ready",),
        ),
        TaskSpec(
            task_id="pr_handoff",
            kind="handoff",
            component="pr",
            instruction="Summarize PR URL, tested SHA and remaining blockers for the human owner.",
            dependencies=("orchestrator_finish",),
            specification={"require_open_pr": True},
            verification_criteria=("handoff_complete",),
        ),
    ]


def workflow_task_from_plan(plan: list[TaskSpec], task_id: str) -> TaskSpec:
    for task in plan:
        if task.task_id == task_id:
            return task
    raise DevelopmentError(f"workflow_task_missing:{task_id}")


class SimulatedDevelopmentProvider:
    """Offline provider with zero paid usage."""

    async def decompose(self, branch: str) -> list[TaskSpec]:
        name = branch.strip()
        if not name or "/" in name or ".." in name:
            raise ValueError("invalid_branch_name")
        return standard_development_workflow_plan(name)