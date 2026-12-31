"""Commit TaskAgent (Experiment 19C stage C4.2)."""
import asyncio
import os
import subprocess
from pathlib import Path

import pytest

from blender_agent.coordination.contracts import (
    AgentExecutionContext,
    AgentExecutionResult,
    invoke_task_agent,
)
from blender_agent.development.agents.commit import CommitAgent
from blender_agent.development.fingerprints import fingerprint_worktree_files
from blender_agent.development.specifications import DevelopmentError, validate_development_task
from blender_agent.planning.task_graph import TaskSpec

BRANCH = "experiment-19c-development-coordination"
CHECKLIST = f"docs/acceptance/{BRANCH}.json"
IMPLEMENTER_TASK_ID = "implement_change"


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
    checklist = root / CHECKLIST
    checklist.parent.mkdir(parents=True)
    checklist.write_text('{"criteria":["commit ok"]}\n', encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "base")
    origin = tmp_path / "origin.git"
    git(root, "init", "--bare", str(origin))
    git(root, "remote", "add", "origin", str(origin))
    git(root, "push", "-u", "origin", BRANCH)
    return root


def commit_task(*, expected_head: str, expected_files=None, commit_message="Commit verified changes") -> TaskSpec:
    files = ["src/app.py"] if expected_files is None else list(expected_files)
    return TaskSpec(
        task_id="commit_change",
        kind="commit",
        component="git",
        instruction="Commit only verified implementer-produced files.",
        dependencies=(IMPLEMENTER_TASK_ID,),
        specification={
            "expected_head": expected_head,
            "expected_files": files,
            "commit_message": commit_message,
            "implementer_task_id": IMPLEMENTER_TASK_ID,
        },
        verification_criteria=("commit_created", "verified_files_only"),
    )


def implementer_result(
    *,
    head: str,
    files_touched=None,
    file_fingerprints=None,
    branch: str = BRANCH,
    status: str = "success",
    changes_within_scope: bool = True,
) -> AgentExecutionResult:
    files = list(files_touched or ["src/app.py"])
    outputs = {
        "branch": branch,
        "head": head,
        "files_touched": files,
        "verification": {"changes_within_scope": changes_within_scope},
    }
    if file_fingerprints is not None:
        outputs["file_fingerprints"] = dict(file_fingerprints)
    return AgentExecutionResult(
        task_id=IMPLEMENTER_TASK_ID,
        status=status,
        agent_id="dev-implementer",
        reason="patch_applied" if status == "success" else "failed",
        outputs=outputs,
    )


def bound_implementer_result(root: Path, *, head: str, files_touched=None, **kwargs) -> AgentExecutionResult:
    files = list(files_touched or ["src/app.py"])
    return implementer_result(
        head=head,
        files_touched=files,
        file_fingerprints=fingerprint_worktree_files(root, files),
        **kwargs,
    )


def commit_context(result: AgentExecutionResult) -> AgentExecutionContext:
    return AgentExecutionContext("dev-commit", completed={IMPLEMENTER_TASK_ID: result})


def apply_verified_change(root: Path) -> None:
    (root / "src" / "app.py").write_text("print('world')\n", encoding="utf-8")


def test_commit_task_specification_is_valid():
    validate_development_task(commit_task(expected_head="abc123"))


def test_commit_agent_commits_verified_implementer_changes(git_repo: Path):
    previous = git(git_repo, "rev-parse", "HEAD")
    apply_verified_change(git_repo)
    agent = CommitAgent(git_repo)
    result = asyncio.run(invoke_task_agent(
        agent,
        commit_task(expected_head=previous),
        commit_context(bound_implementer_result(git_repo, head=previous)),
    ))
    new_head = git(git_repo, "rev-parse", "HEAD")
    assert result.status == "success"
    assert result.outputs["previous_head"] == previous
    assert result.outputs["commit"] == new_head
    assert result.outputs["files_committed"] == ["src/app.py"]
    assert result.outputs["verification"]["commit_created"] is True
    assert result.outputs["verification"]["verified_files_only"] is True
    assert new_head != previous
    assert git(git_repo, "log", "-1", "--pretty=%s") == "Commit verified changes"
    assert git(git_repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD") == "src/app.py"
    assert git(git_repo, "status", "--porcelain") == ""
    assert (git_repo / "src" / "app.py").read_text(encoding="utf-8") == "print('world')\n"


def test_commit_agent_rejects_unexpected_files(git_repo: Path):
    previous = git(git_repo, "rev-parse", "HEAD")
    apply_verified_change(git_repo)
    (git_repo / "extra.txt").write_text("unexpected\n", encoding="utf-8")
    agent = CommitAgent(git_repo)
    result = asyncio.run(invoke_task_agent(
        agent,
        commit_task(expected_head=previous),
        commit_context(bound_implementer_result(git_repo, head=previous)),
    ))
    assert result.status == "failed"
    assert result.reason == "unexpected_files"
    assert git(git_repo, "rev-parse", "HEAD") == previous
    assert (git_repo / "src" / "app.py").read_text(encoding="utf-8") == "print('world')\n"
    assert (git_repo / "extra.txt").read_text(encoding="utf-8") == "unexpected\n"


def test_commit_agent_rejects_changed_head(git_repo: Path):
    previous = git(git_repo, "rev-parse", "HEAD")
    git(git_repo, "commit", "--allow-empty", "-m", "unrelated head move")
    moved = git(git_repo, "rev-parse", "HEAD")
    apply_verified_change(git_repo)
    agent = CommitAgent(git_repo)
    result = asyncio.run(invoke_task_agent(
        agent,
        commit_task(expected_head=previous),
        commit_context(bound_implementer_result(git_repo, head=previous)),
    ))
    assert result.status == "failed"
    assert result.reason in {"head_changed", "checkout_changed"}
    assert git(git_repo, "rev-parse", "HEAD") == moved
    assert (git_repo / "src" / "app.py").read_text(encoding="utf-8") == "print('world')\n"


def test_commit_agent_rejects_unrelated_staged_changes(git_repo: Path):
    previous = git(git_repo, "rev-parse", "HEAD")
    apply_verified_change(git_repo)
    (git_repo / "README.md").write_text("staged unrelated\n", encoding="utf-8")
    git(git_repo, "add", "README.md")
    agent = CommitAgent(git_repo)
    result = asyncio.run(invoke_task_agent(
        agent,
        commit_task(expected_head=previous),
        commit_context(bound_implementer_result(git_repo, head=previous)),
    ))
    assert result.status == "failed"
    assert result.reason == "unrelated_staged_changes"
    assert git(git_repo, "rev-parse", "HEAD") == previous
    staged = git(git_repo, "diff", "--cached", "--name-only")
    assert "README.md" in staged.splitlines()


def test_commit_agent_rejects_acceptance_checklist_changes(git_repo: Path):
    previous = git(git_repo, "rev-parse", "HEAD")
    original = (git_repo / CHECKLIST).read_text(encoding="utf-8")
    (git_repo / CHECKLIST).write_text('{"criteria":["changed"]}\n', encoding="utf-8")
    agent = CommitAgent(git_repo)
    result = asyncio.run(invoke_task_agent(
        agent,
        commit_task(expected_head=previous, expected_files=[CHECKLIST]),
        commit_context(bound_implementer_result(git_repo, head=previous, files_touched=[CHECKLIST])),
    ))
    assert result.status == "failed"
    assert result.reason == "protected_checklist_path"
    assert git(git_repo, "rev-parse", "HEAD") == previous
    assert (git_repo / CHECKLIST).read_text(encoding="utf-8") != original


def test_commit_agent_does_not_push(git_repo: Path):
    previous = git(git_repo, "rev-parse", "HEAD")
    remote_before = git(git_repo, "rev-parse", f"origin/{BRANCH}")
    apply_verified_change(git_repo)
    agent = CommitAgent(git_repo)
    result = asyncio.run(invoke_task_agent(
        agent,
        commit_task(expected_head=previous),
        commit_context(bound_implementer_result(git_repo, head=previous)),
    ))
    assert result.status == "success"
    local_head = git(git_repo, "rev-parse", "HEAD")
    remote_after = git(git_repo, "rev-parse", f"origin/{BRANCH}")
    assert local_head != previous
    assert remote_before == previous
    assert remote_after == previous
    assert remote_after != local_head


def test_commit_agent_requires_verified_implementer_evidence(git_repo: Path):
    previous = git(git_repo, "rev-parse", "HEAD")
    apply_verified_change(git_repo)
    agent = CommitAgent(git_repo)
    result = asyncio.run(invoke_task_agent(
        agent,
        commit_task(expected_head=previous),
        AgentExecutionContext("dev-commit"),
    ))
    assert result.status == "failed"
    assert result.reason == "commit_dependency_missing"
    assert git(git_repo, "rev-parse", "HEAD") == previous


def test_commit_agent_rejects_unverified_implementer_result(git_repo: Path):
    previous = git(git_repo, "rev-parse", "HEAD")
    apply_verified_change(git_repo)
    agent = CommitAgent(git_repo)
    result = asyncio.run(invoke_task_agent(
        agent,
        commit_task(expected_head=previous),
        commit_context(implementer_result(head=previous, changes_within_scope=False)),
    ))
    assert result.status == "failed"
    assert result.reason == "commit_dependency_invalid"
    assert git(git_repo, "rev-parse", "HEAD") == previous


def test_commit_specification_rejects_empty_files():
    with pytest.raises(DevelopmentError, match="unsupported_specification:commit_change"):
        validate_development_task(commit_task(expected_head="abc123", expected_files=[]))
