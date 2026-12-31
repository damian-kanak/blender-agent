"""Safe development resume after checkpoints (Experiment 19C C6.2)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from blender_agent.coordination import coordinator as coordination_coordinator
from blender_agent.coordination.checkpoints import load_checkpoint
from blender_agent.coordination.recovery import CheckpointRecoveryError
from blender_agent.development import coordination as development_coordination
from blender_agent.development.coordination import (
    FULL_COORDINATION_TASK_IDS,
    run_full_development_coordination,
    verify_full_coordination_continuity,
)
from tests.test_dev_full_coordination import (
    BRANCH,
    app_patch,
    coordination_repo,
    finish_with_synced_remote,
    git,
)


class RunInterrupted(Exception):
    pass


class LoggingAgent:
    def __init__(self, inner, calls: list[str]):
        self._inner = inner
        self._calls = calls
        self.agent_id = inner.agent_id

    def supports(self, task):
        return self._inner.supports(task)

    async def execute(self, task, context):
        self._calls.append(task.task_id)
        return await self._inner.execute(task, context)


def interrupt_after_event(*, event: str, task_id: str):
    real_write = coordination_coordinator.write_execution_checkpoint

    def _hook(path, report, **kwargs):
        real_write(path, report, **kwargs)
        if kwargs.get("event") == event and kwargs.get("task_id") == task_id:
            raise RunInterrupted()

    return _hook


def wrap_development_agents(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    real_build = development_coordination.build_development_agents

    def _build(*args, **kwargs):
        return [LoggingAgent(agent, calls) for agent in real_build(*args, **kwargs)]

    monkeypatch.setattr(development_coordination, "build_development_agents", _build)
    return calls


def run_kwargs(repo: Path, checkpoint_dir: Path, *, run_id: str, resume: bool = False) -> dict:
    return {
        "run_id": run_id,
        "repo_root": repo,
        "branch": BRANCH,
        "patch_provider": lambda task, context: app_patch(),
        "finish_provider": finish_with_synced_remote,
        "checkpoint_dir": checkpoint_dir,
        "resume": resume,
    }


def app_contents(repo: Path) -> str:
    return (repo / "src" / "app.py").read_text(encoding="utf-8")


def porcelain(repo: Path) -> str:
    return git(repo, "status", "--porcelain")


def test_resume_after_scope_plan_skips_completed_tasks(
    coordination_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    checkpoint_dir = tmp_path / "resume-scope"
    calls = wrap_development_agents(monkeypatch)
    monkeypatch.setattr(
        coordination_coordinator,
        "write_execution_checkpoint",
        interrupt_after_event(event="task_complete", task_id="scope_plan"),
    )

    with pytest.raises(RunInterrupted):
        asyncio.run(run_full_development_coordination(
            **run_kwargs(coordination_repo, checkpoint_dir, run_id="resume-scope"),
        ))

    assert calls == ["branch_setup", "scope_plan"]
    assert app_contents(coordination_repo) == "print('hello')\n"
    saved = load_checkpoint(checkpoint_dir / "checkpoint.json")
    assert saved["event"] == {"kind": "task_complete", "task_id": "scope_plan", "attempt_index": None}

    report = asyncio.run(run_full_development_coordination(
        **run_kwargs(coordination_repo, checkpoint_dir, run_id="resume-scope", resume=True),
    ))
    assert report.status == "success"
    assert calls == list(FULL_COORDINATION_TASK_IDS)
    assert calls.count("branch_setup") == 1
    assert calls.count("scope_plan") == 1
    verify_full_coordination_continuity(report, expected_branch=BRANCH)
    assert app_contents(coordination_repo) == "print('world')\n"


def test_resume_after_commit_change_skips_completed_tasks(
    coordination_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    checkpoint_dir = tmp_path / "resume-commit"
    calls = wrap_development_agents(monkeypatch)
    monkeypatch.setattr(
        coordination_coordinator,
        "write_execution_checkpoint",
        interrupt_after_event(event="task_complete", task_id="commit_change"),
    )

    with pytest.raises(RunInterrupted):
        asyncio.run(run_full_development_coordination(
            **run_kwargs(coordination_repo, checkpoint_dir, run_id="resume-commit"),
        ))

    assert calls == ["branch_setup", "scope_plan", "implement_change", "commit_change"]
    committed_head = git(coordination_repo, "rev-parse", "HEAD")
    assert app_contents(coordination_repo) == "print('world')\n"
    assert porcelain(coordination_repo) == ""

    report = asyncio.run(run_full_development_coordination(
        **run_kwargs(coordination_repo, checkpoint_dir, run_id="resume-commit", resume=True),
    ))
    assert report.status == "success"
    assert calls == list(FULL_COORDINATION_TASK_IDS)
    for task_id in ("branch_setup", "scope_plan", "implement_change", "commit_change"):
        assert calls.count(task_id) == 1
    verify_full_coordination_continuity(report, expected_branch=BRANCH)
    assert git(coordination_repo, "rev-parse", "HEAD") == committed_head


def test_resume_rejects_dirty_current_worktree_before_mutation(
    coordination_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    checkpoint_dir = tmp_path / "resume-dirty-current"
    calls = wrap_development_agents(monkeypatch)
    monkeypatch.setattr(
        coordination_coordinator,
        "write_execution_checkpoint",
        interrupt_after_event(event="task_complete", task_id="scope_plan"),
    )

    with pytest.raises(RunInterrupted):
        asyncio.run(run_full_development_coordination(
            **run_kwargs(coordination_repo, checkpoint_dir, run_id="resume-dirty-current"),
        ))

    (coordination_repo / "local-dirty.txt").write_text("dirty\n", encoding="utf-8")
    head_before = git(coordination_repo, "rev-parse", "HEAD")

    with pytest.raises(CheckpointRecoveryError, match="current_worktree_dirty"):
        asyncio.run(run_full_development_coordination(
            **run_kwargs(
                coordination_repo,
                checkpoint_dir,
                run_id="resume-dirty-current",
                resume=True,
            ),
        ))

    assert calls == ["branch_setup", "scope_plan"]
    assert app_contents(coordination_repo) == "print('hello')\n"
    assert git(coordination_repo, "rev-parse", "HEAD") == head_before


def test_resume_rejects_saved_dirty_worktree_before_mutation(
    coordination_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    checkpoint_dir = tmp_path / "resume-dirty-saved"
    calls = wrap_development_agents(monkeypatch)
    monkeypatch.setattr(
        coordination_coordinator,
        "write_execution_checkpoint",
        interrupt_after_event(event="task_complete", task_id="scope_plan"),
    )

    with pytest.raises(RunInterrupted):
        asyncio.run(run_full_development_coordination(
            **run_kwargs(coordination_repo, checkpoint_dir, run_id="resume-dirty-saved"),
        ))

    checkpoint_path = checkpoint_dir / "checkpoint.json"
    saved = load_checkpoint(checkpoint_path)
    saved["worktree"]["dirty"] = True
    checkpoint_path.write_text(json.dumps(saved, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    with pytest.raises(CheckpointRecoveryError, match="saved_worktree_dirty"):
        asyncio.run(run_full_development_coordination(
            **run_kwargs(
                coordination_repo,
                checkpoint_dir,
                run_id="resume-dirty-saved",
                resume=True,
            ),
        ))

    assert calls == ["branch_setup", "scope_plan"]
    assert app_contents(coordination_repo) == "print('hello')\n"


def test_resume_rejects_changed_head_before_mutation(
    coordination_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    checkpoint_dir = tmp_path / "resume-head"
    calls = wrap_development_agents(monkeypatch)
    monkeypatch.setattr(
        coordination_coordinator,
        "write_execution_checkpoint",
        interrupt_after_event(event="task_complete", task_id="scope_plan"),
    )

    with pytest.raises(RunInterrupted):
        asyncio.run(run_full_development_coordination(
            **run_kwargs(coordination_repo, checkpoint_dir, run_id="resume-head"),
        ))

    git(coordination_repo, "commit", "--allow-empty", "-m", "drift head")
    drifted_head = git(coordination_repo, "rev-parse", "HEAD")

    with pytest.raises(CheckpointRecoveryError, match="head_mismatch"):
        asyncio.run(run_full_development_coordination(
            **run_kwargs(coordination_repo, checkpoint_dir, run_id="resume-head", resume=True),
        ))

    assert calls == ["branch_setup", "scope_plan"]
    assert app_contents(coordination_repo) == "print('hello')\n"
    assert git(coordination_repo, "rev-parse", "HEAD") == drifted_head


def test_resume_rejects_interrupted_attempt_before_mutation(
    coordination_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    checkpoint_dir = tmp_path / "resume-interrupted"
    calls = wrap_development_agents(monkeypatch)
    monkeypatch.setattr(
        coordination_coordinator,
        "write_execution_checkpoint",
        interrupt_after_event(event="after_attempt", task_id="implement_change"),
    )

    with pytest.raises(RunInterrupted):
        asyncio.run(run_full_development_coordination(
            **run_kwargs(coordination_repo, checkpoint_dir, run_id="resume-interrupted"),
        ))

    saved = load_checkpoint(checkpoint_dir / "checkpoint.json")
    assert saved["event"]["kind"] == "after_attempt"
    app_after_interrupt = app_contents(coordination_repo)
    head_after_interrupt = git(coordination_repo, "rev-parse", "HEAD")
    calls_after_interrupt = list(calls)

    with pytest.raises(CheckpointRecoveryError, match="interrupted_attempt"):
        asyncio.run(run_full_development_coordination(
            **run_kwargs(
                coordination_repo,
                checkpoint_dir,
                run_id="resume-interrupted",
                resume=True,
            ),
        ))

    assert calls == calls_after_interrupt
    assert app_contents(coordination_repo) == app_after_interrupt
    assert git(coordination_repo, "rev-parse", "HEAD") == head_after_interrupt


def test_resume_rejects_completed_run_before_mutation(
    coordination_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    checkpoint_dir = tmp_path / "resume-complete"
    calls = wrap_development_agents(monkeypatch)

    report = asyncio.run(run_full_development_coordination(
        **run_kwargs(coordination_repo, checkpoint_dir, run_id="resume-complete"),
    ))
    assert report.status == "success"
    saved = load_checkpoint(checkpoint_dir / "checkpoint.json")
    assert saved["event"]["kind"] == "run_complete"
    completed_calls = list(calls)
    head = git(coordination_repo, "rev-parse", "HEAD")

    with pytest.raises(CheckpointRecoveryError, match="run_already_complete"):
        asyncio.run(run_full_development_coordination(
            **run_kwargs(
                coordination_repo,
                checkpoint_dir,
                run_id="resume-complete",
                resume=True,
            ),
        ))

    assert calls == completed_calls
    assert git(coordination_repo, "rev-parse", "HEAD") == head


def test_resume_rejects_repository_and_branch_mismatch(
    coordination_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    checkpoint_dir = tmp_path / "resume-identity"
    monkeypatch.setattr(
        coordination_coordinator,
        "write_execution_checkpoint",
        interrupt_after_event(event="task_complete", task_id="scope_plan"),
    )

    with pytest.raises(RunInterrupted):
        asyncio.run(run_full_development_coordination(
            **run_kwargs(coordination_repo, checkpoint_dir, run_id="resume-identity"),
        ))

    checkpoint_path = checkpoint_dir / "checkpoint.json"
    saved = load_checkpoint(checkpoint_path)
    original_worktree = dict(saved["worktree"])

    saved["worktree"] = {**original_worktree, "repository": str(tmp_path / "other-repo")}
    checkpoint_path.write_text(json.dumps(saved, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    with pytest.raises(CheckpointRecoveryError, match="repository_mismatch"):
        asyncio.run(run_full_development_coordination(
            **run_kwargs(
                coordination_repo,
                checkpoint_dir,
                run_id="resume-identity",
                resume=True,
            ),
        ))

    saved["worktree"] = {**original_worktree, "branch": "other-branch"}
    checkpoint_path.write_text(json.dumps(saved, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    with pytest.raises(CheckpointRecoveryError, match="branch_mismatch"):
        asyncio.run(run_full_development_coordination(
            **run_kwargs(
                coordination_repo,
                checkpoint_dir,
                run_id="resume-identity",
                resume=True,
            ),
        ))

    assert app_contents(coordination_repo) == "print('hello')\n"


def test_resume_rejects_plan_mismatch_before_mutation(
    coordination_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    checkpoint_dir = tmp_path / "resume-plan-stage"
    calls = wrap_development_agents(monkeypatch)
    monkeypatch.setattr(
        coordination_coordinator,
        "write_execution_checkpoint",
        interrupt_after_event(event="task_complete", task_id="scope_plan"),
    )

    with pytest.raises(RunInterrupted):
        asyncio.run(run_full_development_coordination(
            **run_kwargs(coordination_repo, checkpoint_dir, run_id="resume-plan-stage"),
        ))

    with pytest.raises(CheckpointRecoveryError, match="plan_mismatch"):
        asyncio.run(run_full_development_coordination(
            run_id="resume-plan-stage",
            repo_root=coordination_repo,
            branch="experiment-19c-other-plan",
            patch_provider=lambda task, context: app_patch(),
            finish_provider=finish_with_synced_remote,
            checkpoint_dir=checkpoint_dir,
            resume=True,
        ))

    assert calls == ["branch_setup", "scope_plan"]
    assert app_contents(coordination_repo) == "print('hello')\n"


def test_resume_rejects_unsafe_later_stage_before_mutation(
    coordination_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    checkpoint_dir = tmp_path / "resume-unsafe-stage"
    calls = wrap_development_agents(monkeypatch)
    monkeypatch.setattr(
        coordination_coordinator,
        "write_execution_checkpoint",
        interrupt_after_event(event="task_complete", task_id="run_tests"),
    )

    with pytest.raises(RunInterrupted):
        asyncio.run(run_full_development_coordination(
            **run_kwargs(coordination_repo, checkpoint_dir, run_id="resume-unsafe-stage"),
        ))

    saved = load_checkpoint(checkpoint_dir / "checkpoint.json")
    assert saved["event"]["task_id"] == "run_tests"
    committed_head = git(coordination_repo, "rev-parse", "HEAD")
    calls_after_interrupt = list(calls)

    with pytest.raises(CheckpointRecoveryError, match="unsafe_resume_stage"):
        asyncio.run(run_full_development_coordination(
            **run_kwargs(
                coordination_repo,
                checkpoint_dir,
                run_id="resume-unsafe-stage",
                resume=True,
            ),
        ))

    assert calls == calls_after_interrupt
    assert git(coordination_repo, "rev-parse", "HEAD") == committed_head
    assert not (coordination_repo / "output/evidence/acceptance.json").exists()

