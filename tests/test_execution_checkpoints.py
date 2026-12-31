"""Persistent execution checkpoints for coordinated runs."""
import asyncio

import pytest

from blender_agent.coordination import coordinator as coordination_coordinator
from blender_agent.coordination.checkpoints import load_checkpoint
from blender_agent.coordination.coordinator import run_coordinated_tasks
from tests.test_bounded_corrections import (
    CorrectingAgent,
    RejectUnlessFixedVerifier,
    retry_safe_chain,
)


class RunInterrupted(Exception):
    pass


def test_completed_run_checkpoint_records_all_attempts(tmp_path):
    checkpoint_dir = tmp_path / "run"
    report = asyncio.run(run_coordinated_tasks(
        run_id="checkpoint-ok",
        tasks=retry_safe_chain(),
        agents=[CorrectingAgent()],
        verifier=RejectUnlessFixedVerifier(),
        checkpoint_dir=checkpoint_dir,
    ))
    assert report.status == "success"
    saved = load_checkpoint(checkpoint_dir / "checkpoint.json")
    assert saved["event"]["kind"] == "run_complete"
    assert len(saved["outcomes"]["b"]["attempts"]) == 2
    assert saved["completed"]["a"]["agent_id"] == "correcting"
    assert not (checkpoint_dir / "checkpoint.json.tmp").exists()


def test_checkpoint_survives_interrupted_run(tmp_path, monkeypatch):
    checkpoint_dir = tmp_path / "interrupted"
    real_write = coordination_coordinator.write_execution_checkpoint

    def interrupt_after_first_b_attempt(path, report, **kwargs):
        real_write(path, report, **kwargs)
        if (
            kwargs.get("event") == "after_attempt"
            and kwargs.get("task_id") == "b"
            and kwargs.get("attempt_index") == 0
        ):
            raise RunInterrupted()

    monkeypatch.setattr(
        coordination_coordinator,
        "write_execution_checkpoint",
        interrupt_after_first_b_attempt,
    )

    with pytest.raises(RunInterrupted):
        asyncio.run(run_coordinated_tasks(
            run_id="checkpoint-cut",
            tasks=retry_safe_chain(),
            agents=[CorrectingAgent()],
            verifier=RejectUnlessFixedVerifier(),
            checkpoint_dir=checkpoint_dir,
        ))

    saved = load_checkpoint(checkpoint_dir / "checkpoint.json")
    assert saved["event"]["kind"] == "after_attempt"
    attempts = saved["outcomes"]["b"]["attempts"]
    assert len(attempts) == 1
    assert attempts[0]["coordinated_status"] == "failed"
    assert saved["completed"]["a"]["outputs"]["fixed"] is False