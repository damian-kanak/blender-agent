"""Git integration tests for fingerprint-bound commits (stage C4.2a)."""
import asyncio
import os
import subprocess
from pathlib import Path

import pytest

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult, invoke_task_agent
from blender_agent.development.agents.commit import CommitAgent
from blender_agent.development.agents.implementer import ImplementerAgent
from blender_agent.development.fingerprints import fingerprint_worktree_files
from blender_agent.development.providers import (
    IMPLEMENTER_TASK_ID,
    standard_development_workflow_plan,
    workflow_task_from_plan,
)
from blender_agent.planning.task_graph import TaskSpec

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
    src = root / "src"
    src.mkdir()
    (src / "app.py").write_text("print('hello')\n", encoding="utf-8")
    (root / "README.md").write_text("readme\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "base")
    return root


def implement_task() -> TaskSpec:
    base = workflow_task_from_plan(standard_development_workflow_plan(BRANCH), IMPLEMENTER_TASK_ID)
    return TaskSpec(
        task_id=base.task_id,
        kind=base.kind,
        component=base.component,
        instruction=base.instruction,
        dependencies=base.dependencies,
        specification={"allowed_paths": ["src/"], "max_loc_delta": 20},
        verification_criteria=base.verification_criteria,
    )


def commit_task(*, expected_head: str, expected_files: list[str]) -> TaskSpec:
    return TaskSpec(
        task_id="commit_change",
        kind="commit",
        component="git",
        instruction="Commit only verified implementer-produced files.",
        dependencies=(IMPLEMENTER_TASK_ID,),
        specification={
            "expected_head": expected_head,
            "expected_files": list(expected_files),
            "commit_message": "Commit verified changes",
            "implementer_task_id": IMPLEMENTER_TASK_ID,
        },
        verification_criteria=("commit_created", "verified_files_only"),
    )


def status_report(*, head: str):
    return {
        "operation": "status",
        "status": "ok",
        "after": {
            "branch": BRANCH,
            "commit": head,
            "dirty": False,
            "issues": [],
        },
    }


def implement_context(run_id: str, git_repo: Path) -> AgentExecutionContext:
    head = git(git_repo, "rev-parse", "HEAD")
    return AgentExecutionContext(
        run_id,
        completed={
            "scope_plan": AgentExecutionResult(
                task_id="scope_plan",
                status="success",
                agent_id="dev-scope-planner",
                reason="plan_validated",
                outputs={"branch": BRANCH, "head": head, "plan_id": "standard-dev-workflow"},
            )
        },
    )


def app_patch() -> str:
    return (
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1 +1 @@\n"
        "-print('hello')\n"
        "+print('world')\n"
    )


def test_commit_rejects_subsequent_modification_of_approved_file(git_repo: Path):
    previous = git(git_repo, "rev-parse", "HEAD")
    implementer = ImplementerAgent(
        git_repo,
        status_provider=lambda **kwargs: status_report(head=previous),
        patch_provider=lambda task, context: app_patch(),
    )
    implemented = asyncio.run(invoke_task_agent(
        implementer,
        implement_task(),
        implement_context("dev-implement", git_repo),
    ))
    assert implemented.status == "success"
    approved = fingerprint_worktree_files(git_repo, ["src/app.py"])
    assert implemented.outputs["file_fingerprints"] == approved
    assert (git_repo / "src" / "app.py").read_text(encoding="utf-8") == "print('world')\n"

    (git_repo / "src" / "app.py").write_text("print('tampered')\n", encoding="utf-8")
    tampered = fingerprint_worktree_files(git_repo, ["src/app.py"])
    assert tampered != approved

    committer = CommitAgent(git_repo)
    result = asyncio.run(invoke_task_agent(
        committer,
        commit_task(expected_head=previous, expected_files=["src/app.py"]),
        AgentExecutionContext("dev-commit", completed={IMPLEMENTER_TASK_ID: implemented}),
    ))
    assert result.status == "failed"
    assert result.reason == "content_fingerprint_mismatch"
    assert git(git_repo, "rev-parse", "HEAD") == previous
    assert git(git_repo, "rev-list", "--count", "HEAD") == "1"
    assert (git_repo / "src" / "app.py").read_text(encoding="utf-8") == "print('tampered')\n"
    assert git(git_repo, "diff", "--cached", "--name-only") == ""
