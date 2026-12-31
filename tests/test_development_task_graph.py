"""Development task graph model (Experiment 19C stage C2)."""
import asyncio

import pytest

from blender_agent.development import (
    DevelopmentError,
    SimulatedDevelopmentProvider,
    standard_development_workflow_plan,
    validate_development_plan,
    validate_development_specifications,
)
from blender_agent.planning.task_graph import PlanningError, TaskSpec

BRANCH = "experiment-19c-development-coordination"


def test_standard_plan_is_valid_and_ordered():
    tasks = standard_development_workflow_plan(BRANCH)
    ordered = validate_development_plan(tasks)
    assert [t.task_id for t in ordered] == [
        "branch_setup",
        "scope_plan",
        "implement_change",
        "run_tests",
        "record_acceptance",
        "orchestrator_finish",
        "pr_handoff",
    ]
    assert ordered[0].kind == "setup" and ordered[0].component == "branch"


def test_simulated_provider_returns_standard_plan():
    tasks = asyncio.run(SimulatedDevelopmentProvider().decompose(BRANCH))
    validate_development_specifications(tasks)
    assert tasks[0].specification["branch_name"] == BRANCH


def test_rejects_invalid_specification_field():
    tasks = list(standard_development_workflow_plan(BRANCH))
    base = tasks[2]
    tasks[2] = TaskSpec(
        task_id=base.task_id,
        kind=base.kind,
        component=base.component,
        instruction=base.instruction,
        dependencies=base.dependencies,
        specification={**base.specification, "extra": True},
        verification_criteria=base.verification_criteria,
    )
    with pytest.raises(DevelopmentError, match="unsupported_specification:implement_change"):
        validate_development_specifications(tasks)


def test_rejects_wrong_kind_component_pair():
    tasks = list(standard_development_workflow_plan(BRANCH))
    base = tasks[0]
    tasks[0] = TaskSpec(
        task_id=base.task_id,
        kind="verify",
        component="branch",
        instruction=base.instruction,
        dependencies=base.dependencies,
        specification=base.specification,
        verification_criteria=base.verification_criteria,
    )
    with pytest.raises(DevelopmentError, match="unsupported_dev_task:branch_setup"):
        validate_development_specifications(tasks)


def test_missing_dependency_raises_planning_error():
    tasks = list(standard_development_workflow_plan(BRANCH))
    base = tasks[-1]
    tasks[-1] = TaskSpec(
        task_id=base.task_id,
        kind=base.kind,
        component=base.component,
        instruction=base.instruction,
        dependencies=("missing_task",),
        specification=base.specification,
        verification_criteria=base.verification_criteria,
    )
    with pytest.raises(PlanningError, match="missing_dependency"):
        validate_development_plan(tasks)


def test_circular_dependency_raises_planning_error():
    tasks = [
        TaskSpec(
            "a",
            "setup",
            "a",
            ("c",),
            component="branch",
            specification={"branch_name": "x", "checklist_path": "docs/acceptance/x.json"},
            verification_criteria=("branch_matches", "checklist_present"),
        ),
        TaskSpec(
            "b",
            "plan",
            "b",
            ("a",),
            component="scope",
            specification={"plan_id": "p", "max_tasks": 3},
            verification_criteria=("plan_fingerprint",),
        ),
        TaskSpec(
            "c",
            "implement",
            "c",
            ("b",),
            component="code",
            specification={"allowed_paths": ["src/"], "max_loc_delta": 10},
            verification_criteria=("changes_within_scope",),
        ),
    ]
    with pytest.raises(PlanningError, match="circular_dependency"):
        validate_development_plan(tasks)