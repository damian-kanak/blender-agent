"""Commit specification binding resolution (Experiment 19C stage C5.2)."""
import asyncio
import os
import subprocess
from pathlib import Path

import pytest

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult, invoke_task_agent
from blender_agent.development.agents.commit import CommitAgent
from blender_agent.development.commit_bindings import commit_head_binding, resolve_commit_specification
from blender_agent.development.fingerprints import fingerprint_worktree_files
from blender_agent.development.providers import (
    COMMIT_TASK_ID,
    IMPLEMENTER_TASK_ID,
    standard_development_workflow_plan,
    workflow_task_from_plan,
)
BRANCH = "experiment-19c-development-coordination"


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


@pytest.fixture
def git_repo(tmp_path, monkeypatch):
    for field in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{field}_NAME", "Fixture")
        monkeypatch.setenv(f"GIT_{field}_EMAIL", "fixture@example.org")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-b", BRANCH)
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("print('hello')\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "base")
    return root


def implementer_result(*, head: str, root: Path | None = None) -> AgentExecutionResult:
    files = ["src/app.py"]
    outputs = {
        "branch": BRANCH,
        "head": head,
        "files_touched": files,
        "verification": {"changes_within_scope": True},
    }
    if root is not None:
        (root / "src" / "app.py").write_text("print('world')\n", encoding="utf-8")
        outputs["file_fingerprints"] = fingerprint_worktree_files(root, files)
    return AgentExecutionResult(
        task_id=IMPLEMENTER_TASK_ID,
        status="success",
        agent_id="dev-implementer",
        reason="patch_applied",
        outputs=outputs,
    )


def standard_commit_task():
    plan = standard_development_workflow_plan(BRANCH)
    return workflow_task_from_plan(plan, COMMIT_TASK_ID)


def test_resolve_bindings_from_verified_implementer_outputs(git_repo: Path):
    head = git(git_repo, "rev-parse", "HEAD")
    task = standard_commit_task()
    assert task.specification["expected_head"] == commit_head_binding(IMPLEMENTER_TASK_ID)
    context = AgentExecutionContext(
        "bind",
        completed={IMPLEMENTER_TASK_ID: implementer_result(head=head)},
    )
    resolved, reason, outputs = resolve_commit_specification(task, context)
    assert reason is None
    assert outputs == {}
    assert resolved is not None
    assert resolved.expected_head == head
    assert resolved.expected_files == ["src/app.py"]
    assert resolved.implementer_task_id == IMPLEMENTER_TASK_ID


def test_resolve_rejects_missing_dependency_output():
    task = standard_commit_task()
    resolved, reason, outputs = resolve_commit_specification(task, AgentExecutionContext("bind"))
    assert resolved is None
    assert reason == "commit_dependency_missing"
    assert outputs["dependency_task_id"] == IMPLEMENTER_TASK_ID


def test_resolve_rejects_invalid_dependency_output():
    task = standard_commit_task()
    failed = AgentExecutionResult(
        task_id=IMPLEMENTER_TASK_ID,
        status="failed",
        agent_id="dev-implementer",
        reason="patch_failed",
        outputs={},
    )
    resolved, reason, outputs = resolve_commit_specification(
        task,
        AgentExecutionContext("bind", completed={IMPLEMENTER_TASK_ID: failed}),
    )
    assert resolved is None
    assert reason == "commit_dependency_invalid"


def test_resolve_rejects_unresolved_head_binding():
    task = standard_commit_task()
    incomplete = AgentExecutionResult(
        task_id=IMPLEMENTER_TASK_ID,
        status="success",
        agent_id="dev-implementer",
        reason="patch_applied",
        outputs={
            "files_touched": ["src/app.py"],
            "verification": {"changes_within_scope": True},
        },
    )
    resolved, reason, _outputs = resolve_commit_specification(
        task,
        AgentExecutionContext("bind", completed={IMPLEMENTER_TASK_ID: incomplete}),
    )
    assert resolved is None
    assert reason == "commit_binding_unresolved:expected_head"


def test_resolve_rejects_binding_mismatch_for_wrong_task_reference():
    plan = list(standard_development_workflow_plan(BRANCH))
    commit = workflow_task_from_plan(plan, COMMIT_TASK_ID)
    from blender_agent.planning.task_graph import TaskSpec

    mismatched = TaskSpec(
        task_id=commit.task_id,
        kind=commit.kind,
        component=commit.component,
        instruction=commit.instruction,
        dependencies=commit.dependencies,
        specification={
            **commit.specification,
            "implementer_task_id": IMPLEMENTER_TASK_ID,
            "expected_head": "other_task.head",
        },
        verification_criteria=commit.verification_criteria,
    )
    head = "a" * 40
    resolved, reason, _outputs = resolve_commit_specification(
        mismatched,
        AgentExecutionContext("bind", completed={IMPLEMENTER_TASK_ID: implementer_result(head=head)}),
    )
    assert resolved is None
    assert reason == "commit_binding_mismatch:expected_head"


def test_commit_agent_commits_using_plan_bindings_without_mutating_task(git_repo: Path):
    previous = git(git_repo, "rev-parse", "HEAD")
    task = standard_commit_task()
    original_spec = dict(task.specification)
    context = AgentExecutionContext(
        "dev-commit",
        completed={IMPLEMENTER_TASK_ID: implementer_result(head=previous, root=git_repo)},
    )
    agent = CommitAgent(git_repo)
    result = asyncio.run(invoke_task_agent(agent, task, context))
    assert task.specification == original_spec
    assert result.status == "success"
    assert git(git_repo, "rev-parse", "HEAD") != previous
    assert task.specification["expected_head"] == commit_head_binding(IMPLEMENTER_TASK_ID)