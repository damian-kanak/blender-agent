"""Coordinator wiring for partial development workflow execution (Experiment 19C C5.3+)."""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from blender_agent.coordination.coordinator import run_coordinated_tasks
from blender_agent.coordination.contracts import AgentExecutionContext, TaskAgent
from blender_agent.coordination.models import CoordinationRunReport
from blender_agent.coordination.recovery import CheckpointRecoveryError
from blender_agent.development.acceptance_observations import acceptance_observations
from blender_agent.development.agents import (
    BranchSetupAgent,
    CommitAgent,
    ImplementerAgent,
    OrchestratorFinishAgent,
    PrHandoffAgent,
    RecordAcceptanceAgent,
    RunTestsAgent,
)
from blender_agent.development.agents.orchestrator_finish import FinishProvider
from blender_agent.development.agents.scope_planner import ScopePlannerAgent
from blender_agent.development.checkpoints import worktree_checkpoint_provider
from blender_agent.development.orchestrator_client import fetch_development_status
from blender_agent.development.recovery import validate_development_resume
from blender_agent.development.workflow import MANDATORY_STAGE_IDS
from blender_agent.development.live_implement_harness import live_patch_billing_summary
from blender_agent.development.offline_model_harness import simulated_patch_billing_summary
from blender_agent.development.patch_provider import ModelPatchProvider
from blender_agent.development.providers import (
    IMPLEMENTER_TASK_ID,
    standard_development_workflow_plan,
    workflow_task_from_plan,
)
from blender_agent.development.specifications import DevelopmentError
from blender_agent.planning.task_graph import TaskSpec

PARTIAL_COORDINATION_TASK_IDS = (
    "branch_setup",
    "scope_plan",
    "implement_change",
    "commit_change",
    "run_tests",
)

ACCEPTANCE_COORDINATION_TASK_IDS = PARTIAL_COORDINATION_TASK_IDS + ("record_acceptance",)

FULL_COORDINATION_TASK_IDS = MANDATORY_STAGE_IDS


def partial_coordination_tasks(branch: str) -> list[TaskSpec]:
    """Return the prefix of the standard plan executed under the coordinator in C5.3."""
    plan = standard_development_workflow_plan(branch)
    return [workflow_task_from_plan(plan, task_id) for task_id in PARTIAL_COORDINATION_TASK_IDS]


def acceptance_coordination_tasks(branch: str) -> list[TaskSpec]:
    """Return branch → acceptance stages for coordinated execution (C5.4)."""
    plan = standard_development_workflow_plan(branch)
    return [workflow_task_from_plan(plan, task_id) for task_id in ACCEPTANCE_COORDINATION_TASK_IDS]


def full_coordination_tasks(branch: str) -> list[TaskSpec]:
    """Return the complete eight-stage development graph (C5.7)."""
    plan = standard_development_workflow_plan(branch)
    return [workflow_task_from_plan(plan, task_id) for task_id in FULL_COORDINATION_TASK_IDS]


def with_model_implement_specification(
    tasks: list[TaskSpec],
    *,
    source_files: tuple[str, ...],
    max_context_bytes: int = 100_000,
    instruction: str | None = None,
    allowed_paths: tuple[str, ...] | None = None,
    validate_print_literal: str | None = None,
) -> list[TaskSpec]:
    """Add bounded ``source_files`` to the implement stage while keeping predefined tasks unchanged."""
    updated: list[TaskSpec] = []
    for task in tasks:
        if task.task_id != IMPLEMENTER_TASK_ID:
            updated.append(task)
            continue
        spec = dict(task.specification)
        spec["source_files"] = list(source_files)
        spec["max_context_bytes"] = max_context_bytes
        if allowed_paths is not None:
            spec["allowed_paths"] = list(allowed_paths)
        if validate_print_literal is not None:
            spec["validate_print_literal"] = validate_print_literal
        field_overrides: dict[str, Any] = {}
        if instruction is not None:
            field_overrides["instruction"] = instruction
        updated.append(replace(task, specification=spec, **field_overrides))
    return updated


def coordination_tasks_for_implement_mode(
    tasks: list[TaskSpec],
    *,
    model_patch_provider: ModelPatchProvider | None,
    model_implement_source_files: tuple[str, ...] | None,
    max_context_bytes: int = 100_000,
    model_implement_instruction: str | None = None,
    model_implement_allowed_paths: tuple[str, ...] | None = None,
    model_validate_print_literal: str | None = None,
) -> list[TaskSpec]:
    if model_patch_provider is None:
        return tasks
    if not model_implement_source_files:
        raise DevelopmentError("model_implement_source_files_required")
    return with_model_implement_specification(
        tasks,
        source_files=model_implement_source_files,
        max_context_bytes=max_context_bytes,
        instruction=model_implement_instruction,
        allowed_paths=model_implement_allowed_paths,
        validate_print_literal=model_validate_print_literal,
    )


def extract_simulated_patch_billing(report: CoordinationRunReport) -> dict[str, Any] | None:
    return extract_patch_billing(report, patch_provider_mode="simulated_model_gateway")


def extract_patch_billing(
    report: CoordinationRunReport,
    *,
    patch_provider_mode: str,
) -> dict[str, Any] | None:
    outcome = report.outcomes.get(IMPLEMENTER_TASK_ID)
    if outcome is None or outcome.result is None:
        return None
    usage = (outcome.result.outputs or {}).get("patch_generation")
    if not usage:
        return None
    if patch_provider_mode == "live_model_gateway":
        return live_patch_billing_summary(usage)
    return simulated_patch_billing_summary(usage)


def intelligent_implement_workflow_execution_metadata(
    *,
    simulated_github_pr: bool = True,
    patch_provider_mode: str = "simulated_model_gateway",
    workflow_succeeded: bool = False,
) -> dict[str, Any]:
    meta = full_workflow_execution_metadata(
        simulated_github_pr=simulated_github_pr,
        workflow_succeeded=workflow_succeeded,
    )
    meta["implement_mode"] = "model_patch_provider"
    meta["patch_provider_mode"] = patch_provider_mode
    meta["model_usage_mode"] = "live" if patch_provider_mode == "live_model_gateway" else "simulated"
    meta["github_metadata_mode"] = "simulated" if simulated_github_pr else "live"
    return meta


StatusProvider = Callable[..., dict[str, Any]]


def build_development_agents(
    repo_root: Path,
    *,
    patch_provider: Callable[..., str],
    model_patch_provider: ModelPatchProvider | None = None,
    test_provider: Callable[[Path], dict[str, Any]] | None = None,
    observation_provider: Callable[..., Any] | None = None,
    status_provider: StatusProvider | None = None,
    finish_provider: FinishProvider | None = None,
) -> list[TaskAgent]:
    if status_provider is None:
        status_provider = lambda **kwargs: fetch_development_status(
            repo_root,
            online=kwargs.get("online", False),
        )
    finish_kwargs: dict[str, Any] = {"status_provider": status_provider}
    if finish_provider is not None:
        finish_kwargs["finish_provider"] = finish_provider
    return [
        BranchSetupAgent(repo_root),
        ScopePlannerAgent(repo_root=repo_root),
        ImplementerAgent(
            repo_root,
            patch_provider=patch_provider,
            model_patch_provider=model_patch_provider,
        ),
        CommitAgent(repo_root),
        RunTestsAgent(repo_root, test_provider=test_provider, status_provider=status_provider),
        RecordAcceptanceAgent(repo_root, observation_provider=observation_provider),
        OrchestratorFinishAgent(repo_root, **finish_kwargs),
        PrHandoffAgent(repo_root, status_provider=status_provider),
    ]


def partial_workflow_execution_metadata() -> dict[str, Any]:
    return {
        "workflow_mode": "partial",
        "stages": list(PARTIAL_COORDINATION_TASK_IDS),
        "acceptance_claimed": False,
        "note": "Partial development coordination only; not full acceptance or finish.",
    }


def acceptance_workflow_execution_metadata() -> dict[str, Any]:
    return {
        "workflow_mode": "partial_with_acceptance",
        "stages": list(ACCEPTANCE_COORDINATION_TASK_IDS),
        "acceptance_claimed": False,
        "note": "Coordinated acceptance recording with independent observations; not finish or merge.",
    }


def full_workflow_execution_metadata(
    *,
    simulated_github_pr: bool = True,
    workflow_succeeded: bool = False,
) -> dict[str, Any]:
    label = "simulated_github_pr_metadata" if simulated_github_pr else "live_github_pr_metadata"
    return {
        "workflow_mode": "full",
        "stages": list(FULL_COORDINATION_TASK_IDS),
        "acceptance_claimed": workflow_succeeded,
        "simulated_evidence": simulated_github_pr,
        "evidence_label": label,
        "note": "Full eight-agent coordination through PR handoff; human merge only.",
    }


def independent_checklist_observation_provider(repo_root: Path):
    """Build observations by re-reading the repo (not coordinator outputs alone)."""

    def provider(task: TaskSpec, context: AgentExecutionContext) -> dict[str, Any]:
        tests = context.completed["run_tests"]
        head = tests.outputs["head"]
        checklist_path = task.specification["checklist_path"]
        checklist = json.loads((repo_root / checklist_path).read_text(encoding="utf-8"))
        criteria: dict[str, bool] = {}
        for name in checklist["criteria"]:
            criteria[name] = _observe_criterion_independently(repo_root, name)
        return acceptance_observations(commit=head, criteria=criteria)

    return provider


def _observe_criterion_independently(repo_root: Path, criterion: str) -> bool:
    if criterion == "partial workflow ok":
        from blender_agent.development.live_demo_validation import app_runtime_output_matches_literal

        return app_runtime_output_matches_literal(repo_root, literal="world")
    return False


def verify_partial_workflow_continuity(
    report: CoordinationRunReport,
    *,
    expected_branch: str,
) -> dict[str, Any]:
    """Check branch and commit continuity across successful partial stages."""
    if report.status != "success":
        raise DevelopmentError("partial_workflow_not_successful")

    setup = _require_success(report, "branch_setup")
    scope = _require_success(report, "scope_plan")
    implement = _require_success(report, "implement_change")
    commit = _require_success(report, "commit_change")
    tests = _require_success(report, "run_tests")

    branch = setup.outputs.get("branch")
    if branch != expected_branch:
        raise DevelopmentError("branch_continuity_broken")

    for stage in (scope, implement, commit, tests):
        if stage.outputs.get("branch") not in (None, branch, expected_branch):
            raise DevelopmentError("branch_continuity_broken")

    implement_head = implement.outputs.get("head")
    previous_head = commit.outputs.get("previous_head")
    commit_sha = commit.outputs.get("commit")
    tests_head = tests.outputs.get("head")

    if not isinstance(implement_head, str) or not implement_head:
        raise DevelopmentError("implement_head_missing")
    if previous_head != implement_head:
        raise DevelopmentError("commit_previous_head_mismatch")
    if not isinstance(commit_sha, str) or commit_sha == implement_head:
        raise DevelopmentError("commit_head_not_advanced")
    if tests_head != commit_sha:
        raise DevelopmentError("tests_head_mismatch")

    return {
        "branch": branch,
        "implement_head": implement_head,
        "commit": commit_sha,
        "tests_head": tests_head,
        **partial_workflow_execution_metadata(),
    }


def verify_acceptance_coordination_continuity(
    report: CoordinationRunReport,
    *,
    expected_branch: str,
) -> dict[str, Any]:
    """Verify partial continuity plus acceptance recorded at the tested commit."""
    continuity = verify_partial_workflow_continuity(report, expected_branch=expected_branch)
    acceptance = _require_success(report, "record_acceptance")
    commit_sha = continuity["commit"]
    if acceptance.outputs.get("head") != commit_sha:
        raise DevelopmentError("acceptance_head_mismatch")
    if acceptance.outputs.get("acceptance_commit") != commit_sha:
        raise DevelopmentError("acceptance_commit_mismatch")
    return {
        **continuity,
        "acceptance_commit": acceptance.outputs.get("acceptance_commit"),
        "acceptance_recorded": True,
        **acceptance_workflow_execution_metadata(),
    }


def verify_full_coordination_continuity(
    report: CoordinationRunReport,
    *,
    expected_branch: str,
    simulated_github_pr: bool = True,
) -> dict[str, Any]:
    """Verify acceptance continuity plus finish awaiting approval and PR handoff."""
    continuity = verify_acceptance_coordination_continuity(report, expected_branch=expected_branch)
    finish = _require_success(report, "orchestrator_finish")
    handoff = _require_success(report, "pr_handoff")
    commit_sha = continuity["commit"]
    if finish.outputs.get("head") != commit_sha:
        raise DevelopmentError("finish_head_mismatch")
    if finish.outputs.get("finish_status") != "awaiting_approval":
        raise DevelopmentError("finish_not_awaiting_approval")
    if handoff.outputs.get("tested_sha") != commit_sha:
        raise DevelopmentError("handoff_sha_mismatch")
    pr_number = finish.outputs.get("pr_number")
    if not isinstance(pr_number, int):
        raise DevelopmentError("finish_pr_number_missing")
    if handoff.outputs.get("pr_url") is None:
        raise DevelopmentError("handoff_pr_url_missing")
    verification = handoff.outputs.get("verification") or {}
    if verification.get("handoff_complete") is not True:
        raise DevelopmentError("handoff_incomplete")
    return {
        **continuity,
        "finish_status": finish.outputs.get("finish_status"),
        "pr_number": pr_number,
        "pr_url": handoff.outputs.get("pr_url"),
        "handoff_blockers": handoff.outputs.get("blockers") or [],
        "handoff_complete": True,
        **full_workflow_execution_metadata(
            simulated_github_pr=simulated_github_pr,
            workflow_succeeded=True,
        ),
    }


def _require_success(report: CoordinationRunReport, task_id: str):
    outcome = report.outcomes.get(task_id)
    if outcome is None or outcome.status != "success" or outcome.result is None:
        raise DevelopmentError(f"stage_not_successful:{task_id}")
    return outcome.result


async def run_partial_development_coordination(
    *,
    run_id: str,
    repo_root: Path,
    branch: str,
    patch_provider: Callable[..., str],
    model_patch_provider: ModelPatchProvider | None = None,
    model_implement_source_files: tuple[str, ...] | None = None,
    test_provider: Callable[[Path], dict[str, Any]] | None = None,
) -> CoordinationRunReport:
    """Run branch → scope → implement → commit → tests through the 19B coordinator."""
    tasks = coordination_tasks_for_implement_mode(
        partial_coordination_tasks(branch),
        model_patch_provider=model_patch_provider,
        model_implement_source_files=model_implement_source_files,
    )
    return await run_coordinated_tasks(
        run_id=run_id,
        tasks=tasks,
        agents=build_development_agents(
            repo_root,
            patch_provider=patch_provider,
            model_patch_provider=model_patch_provider,
            test_provider=test_provider,
        ),
        checkpoint_dir=None,
        resume=False,
    )


async def run_acceptance_development_coordination(
    *,
    run_id: str,
    repo_root: Path,
    branch: str,
    patch_provider: Callable[..., str],
    model_patch_provider: ModelPatchProvider | None = None,
    model_implement_source_files: tuple[str, ...] | None = None,
    test_provider: Callable[[Path], dict[str, Any]] | None = None,
    observation_provider: Callable[..., Any] | None = None,
) -> CoordinationRunReport:
    """Run coordinated workflow through record_acceptance (C5.4)."""
    observation_provider = observation_provider or independent_checklist_observation_provider(repo_root)
    tasks = coordination_tasks_for_implement_mode(
        acceptance_coordination_tasks(branch),
        model_patch_provider=model_patch_provider,
        model_implement_source_files=model_implement_source_files,
    )
    return await run_coordinated_tasks(
        run_id=run_id,
        tasks=tasks,
        agents=build_development_agents(
            repo_root,
            patch_provider=patch_provider,
            model_patch_provider=model_patch_provider,
            test_provider=test_provider,
            observation_provider=observation_provider,
        ),
        checkpoint_dir=None,
        resume=False,
    )


async def run_full_development_coordination(
    *,
    run_id: str,
    repo_root: Path,
    branch: str,
    patch_provider: Callable[..., str],
    model_patch_provider: ModelPatchProvider | None = None,
    model_implement_source_files: tuple[str, ...] | None = None,
    model_implement_instruction: str | None = None,
    model_implement_allowed_paths: tuple[str, ...] | None = None,
    model_validate_print_literal: str | None = None,
    test_provider: Callable[[Path], dict[str, Any]] | None = None,
    observation_provider: Callable[..., Any] | None = None,
    status_provider: StatusProvider | None = None,
    finish_provider: FinishProvider | None = None,
    checkpoint_dir: Path | None = None,
    resume: bool = False,
) -> CoordinationRunReport:
    """Run the complete eight-agent development workflow under the coordinator (C5.7)."""
    observation_provider = observation_provider or independent_checklist_observation_provider(repo_root)
    tasks = coordination_tasks_for_implement_mode(
        full_coordination_tasks(branch),
        model_patch_provider=model_patch_provider,
        model_implement_source_files=model_implement_source_files,
        model_implement_instruction=model_implement_instruction,
        model_implement_allowed_paths=model_implement_allowed_paths,
        model_validate_print_literal=model_validate_print_literal,
    )
    if resume:
        if checkpoint_dir is None:
            raise CheckpointRecoveryError("checkpoint_missing")
        validate_development_resume(
            checkpoint_dir / "checkpoint.json",
            repo_root=repo_root,
            tasks=tasks,
            run_id=run_id,
        )
    worktree_provider = (
        worktree_checkpoint_provider(repo_root) if checkpoint_dir is not None else None
    )
    return await run_coordinated_tasks(
        run_id=run_id,
        tasks=tasks,
        agents=build_development_agents(
            repo_root,
            patch_provider=patch_provider,
            model_patch_provider=model_patch_provider,
            test_provider=test_provider,
            observation_provider=observation_provider,
            status_provider=status_provider,
            finish_provider=finish_provider,
        ),
        checkpoint_dir=checkpoint_dir,
        checkpoint_worktree_provider=worktree_provider,
        resume=resume,
    )
