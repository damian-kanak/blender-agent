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
from blender_agent.development.providers import (
    COMMIT_FILES_BINDING,
    COMMIT_HEAD_BINDING,
    COMMIT_TASK_ID,
    IMPLEMENTER_TASK_ID,
    workflow_task_from_plan,
)
from blender_agent.planning.task_graph import PlanningError, TaskSpec, validate_task_graph

BRANCH = "experiment-19c-development-coordination"


def test_standard_plan_is_valid_and_ordered():
    tasks = standard_development_workflow_plan(BRANCH)
    ordered = validate_development_plan(tasks)
    assert [t.task_id for t in ordered] == [
        "branch_setup",
        "scope_plan",
        IMPLEMENTER_TASK_ID,
        COMMIT_TASK_ID,
        "run_tests",
        "record_acceptance",
        "orchestrator_finish",
        "pr_handoff",
    ]
    commit = next(task for task in ordered if task.task_id == COMMIT_TASK_ID)
    assert commit.specification == {
        "expected_head": COMMIT_HEAD_BINDING,
        "expected_files": [COMMIT_FILES_BINDING],
        "commit_message": "Record verified development changes",
        "implementer_task_id": IMPLEMENTER_TASK_ID,
    }
    assert ordered[0].kind == "setup" and ordered[0].component == "branch"


def test_simulated_provider_returns_standard_plan():
    tasks = asyncio.run(SimulatedDevelopmentProvider().decompose(BRANCH))
    validate_development_specifications(tasks)
    assert tasks[0].specification["branch_name"] == BRANCH


def test_rejects_invalid_specification_field():
    tasks = list(standard_development_workflow_plan(BRANCH))
    base = workflow_task_from_plan(tasks, IMPLEMENTER_TASK_ID)
    index = next(i for i, task in enumerate(tasks) if task.task_id == IMPLEMENTER_TASK_ID)
    tasks[index] = TaskSpec(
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
    tasks = [
        TaskSpec(
            "only",
            "setup",
            "x",
            ("missing",),
            component="branch",
            specification={"branch_name": "b", "checklist_path": "docs/acceptance/b.json"},
            verification_criteria=("branch_matches", "checklist_present"),
        ),
    ]
    with pytest.raises(PlanningError, match="missing_dependency"):
        validate_task_graph(tasks)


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
        validate_task_graph(tasks)


def test_rejects_non_test_command_on_tests_task():
    tasks = list(standard_development_workflow_plan(BRANCH))
    base = workflow_task_from_plan(tasks, "run_tests")
    tasks[3] = TaskSpec(
        task_id=base.task_id,
        kind=base.kind,
        component=base.component,
        instruction=base.instruction,
        dependencies=base.dependencies,
        specification={"orchestrator_command": "finish"},
        verification_criteria=base.verification_criteria,
    )
    with pytest.raises(DevelopmentError, match="unsupported_orchestrator_command:run_tests"):
        validate_development_specifications(tasks)


def test_rejects_non_finish_command_on_finish_task():
    tasks = list(standard_development_workflow_plan(BRANCH))
    base = workflow_task_from_plan(tasks, "orchestrator_finish")
    tasks[5] = TaskSpec(
        task_id=base.task_id,
        kind=base.kind,
        component=base.component,
        instruction=base.instruction,
        dependencies=base.dependencies,
        specification={"orchestrator_command": "test"},
        verification_criteria=base.verification_criteria,
    )
    with pytest.raises(DevelopmentError, match="unsupported_orchestrator_command:orchestrator_finish"):
        validate_development_specifications(tasks)


def test_rejects_missing_mandatory_stage():
    tasks = [t for t in standard_development_workflow_plan(BRANCH) if t.task_id != "implement_change"]
    with pytest.raises(DevelopmentError, match="missing_mandatory_stage:implement_change"):
        validate_development_plan(tasks)


def test_rejects_changed_plan_id():
    tasks = list(standard_development_workflow_plan(BRANCH))
    scope = tasks[1]
    tasks[1] = TaskSpec(
        task_id=scope.task_id,
        kind=scope.kind,
        component=scope.component,
        instruction=scope.instruction,
        dependencies=scope.dependencies,
        specification={**scope.specification, "plan_id": "custom-plan"},
        verification_criteria=scope.verification_criteria,
    )
    with pytest.raises(DevelopmentError, match="workflow_plan_id_mismatch:scope_plan"):
        validate_development_plan(tasks)


def test_rejects_bypassed_commit_stage():
    tasks = list(standard_development_workflow_plan(BRANCH))
    tests = next(task for task in tasks if task.task_id == "run_tests")
    replaced = [task if task.task_id != "run_tests" else TaskSpec(
        task_id=tests.task_id,
        kind=tests.kind,
        component=tests.component,
        instruction=tests.instruction,
        dependencies=(IMPLEMENTER_TASK_ID,),
        specification=tests.specification,
        verification_criteria=tests.verification_criteria,
    ) for task in tasks]
    with pytest.raises(DevelopmentError, match="workflow_dependency_violation:run_tests"):
        validate_development_plan(replaced)


def test_rejects_missing_commit_stage():
    tasks = [task for task in standard_development_workflow_plan(BRANCH) if task.task_id != COMMIT_TASK_ID]
    with pytest.raises(DevelopmentError, match=f"missing_mandatory_stage:{COMMIT_TASK_ID}"):
        validate_development_plan(tasks)


def test_rejects_bypassed_test_stage():
    tasks = list(standard_development_workflow_plan(BRANCH))
    base = workflow_task_from_plan(tasks, "record_acceptance")
    index = next(i for i, task in enumerate(tasks) if task.task_id == "record_acceptance")
    tasks[index] = TaskSpec(
        task_id=base.task_id,
        kind=base.kind,
        component=base.component,
        instruction=base.instruction,
        dependencies=(COMMIT_TASK_ID,),
        specification=base.specification,
        verification_criteria=base.verification_criteria,
    )
    with pytest.raises(DevelopmentError, match="workflow_dependency_violation:record_acceptance"):
        validate_development_plan(tasks)