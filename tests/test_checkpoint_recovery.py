"""Safe resume from execution checkpoints bound to the original task plan."""
import asyncio

import pytest

from blender_agent.coordination import coordinator as coordination_coordinator
from blender_agent.coordination.coordinator import run_coordinated_tasks
from blender_agent.coordination.checkpoints import atomic_write_json, load_checkpoint
from blender_agent.coordination.recovery import (
    CheckpointRecoveryError,
    build_plan_fingerprint,
    validate_checkpoint_for_resume,
)
from blender_agent.planning.providers import MOTORCYCLE_FRONT_WHEEL, motorcycle_front_wheel_plan
from blender_agent.planning.task_graph import TaskSpec
from tests.test_task_coordination import RecordingAgent
from tests.test_bounded_corrections import (
    CorrectingAgent,
    RejectUnlessFixedVerifier,
    retry_safe_chain,
)


class RunInterrupted(Exception):
    pass


class TaskCallLogAgent:
    agent_id = "call-log"

    def __init__(self):
        self.calls: list[str] = []

    def supports(self, task: TaskSpec) -> bool:
        return True

    async def execute(self, task: TaskSpec, context):
        from blender_agent.coordination.contracts import AgentExecutionResult

        self.calls.append(task.task_id)
        fixed = context.verification_feedback is not None
        return AgentExecutionResult(
            task_id=task.task_id,
            status="success",
            agent_id=self.agent_id,
            outputs={"fixed": fixed},
        )


def interrupt_after_task_complete(task_id: str):
    real_write = coordination_coordinator.write_execution_checkpoint

    def _hook(path, report, **kwargs):
        real_write(path, report, **kwargs)
        if kwargs.get("event") == "task_complete" and kwargs.get("task_id") == task_id:
            raise RunInterrupted()

    return _hook


def test_resume_skips_completed_tasks(tmp_path, monkeypatch):
    checkpoint_dir = tmp_path / "resume"
    tasks = retry_safe_chain()
    agent = TaskCallLogAgent()
    verifier = RejectUnlessFixedVerifier()
    monkeypatch.setattr(
        coordination_coordinator,
        "write_execution_checkpoint",
        interrupt_after_task_complete("a"),
    )

    with pytest.raises(RunInterrupted):
        asyncio.run(run_coordinated_tasks(
            run_id="resume-run",
            tasks=tasks,
            agents=[agent],
            verifier=verifier,
            checkpoint_dir=checkpoint_dir,
        ))

    report = asyncio.run(run_coordinated_tasks(
        run_id="resume-run",
        tasks=tasks,
        agents=[agent],
        verifier=verifier,
        checkpoint_dir=checkpoint_dir,
        resume=True,
    ))
    assert report.status == "success"
    assert agent.calls == ["a", "b", "b", "c"]


def test_resume_rejects_changed_plan(tmp_path, monkeypatch):
    checkpoint_dir = tmp_path / "plan"
    tasks = retry_safe_chain()
    agent = TaskCallLogAgent()
    monkeypatch.setattr(
        coordination_coordinator,
        "write_execution_checkpoint",
        interrupt_after_task_complete("a"),
    )

    with pytest.raises(RunInterrupted):
        asyncio.run(run_coordinated_tasks(
            run_id="plan-run",
            tasks=tasks,
            agents=[agent],
            checkpoint_dir=checkpoint_dir,
        ))

    changed = list(tasks)
    changed[-1] = TaskSpec(
        changed[-1].task_id,
        changed[-1].kind,
        "Changed instruction.",
        changed[-1].dependencies,
        component=changed[-1].component,
        specification=changed[-1].specification,
        retry_safe=changed[-1].retry_safe,
    )
    with pytest.raises(CheckpointRecoveryError, match="plan_mismatch"):
        asyncio.run(run_coordinated_tasks(
            run_id="plan-run",
            tasks=changed,
            agents=[agent],
            checkpoint_dir=checkpoint_dir,
            resume=True,
        ))


def test_resume_rejects_interrupted_attempt_checkpoint(tmp_path, monkeypatch):
    checkpoint_dir = tmp_path / "interrupted"
    tasks = retry_safe_chain()
    real_write = coordination_coordinator.write_execution_checkpoint

    def interrupt_mid_attempt(path, report, **kwargs):
        real_write(path, report, **kwargs)
        if kwargs.get("event") == "after_attempt" and kwargs.get("task_id") == "b":
            raise RunInterrupted()

    monkeypatch.setattr(
        coordination_coordinator,
        "write_execution_checkpoint",
        interrupt_mid_attempt,
    )

    with pytest.raises(RunInterrupted):
        asyncio.run(run_coordinated_tasks(
            run_id="mid-b",
            tasks=tasks,
            agents=[TaskCallLogAgent()],
            verifier=RejectUnlessFixedVerifier(),
            checkpoint_dir=checkpoint_dir,
        ))

    with pytest.raises(CheckpointRecoveryError, match="interrupted_attempt"):
        asyncio.run(run_coordinated_tasks(
            run_id="mid-b",
            tasks=tasks,
            agents=[TaskCallLogAgent()],
            verifier=RejectUnlessFixedVerifier(),
            checkpoint_dir=checkpoint_dir,
            resume=True,
        ))


def test_wheel_plan_fingerprint_matches_after_json_roundtrip(tmp_path):
    tasks = motorcycle_front_wheel_plan(MOTORCYCLE_FRONT_WHEEL)
    fingerprint = build_plan_fingerprint(tasks)
    path = tmp_path / "checkpoint.json"
    atomic_write_json(path, {"plan": fingerprint})
    loaded = load_checkpoint(path)
    validate_checkpoint_for_resume(
        {
            "run_id": "wheel-run",
            "plan": loaded["plan"],
            "event": {"kind": "task_complete", "task_id": "tyre"},
            "outcomes": {},
        },
        tasks=tasks,
        run_id="wheel-run",
    )


def test_resume_skips_completed_wheel_plan_tasks(tmp_path, monkeypatch):
    checkpoint_dir = tmp_path / "wheel-resume"
    tasks = motorcycle_front_wheel_plan(MOTORCYCLE_FRONT_WHEEL)
    recorder = RecordingAgent()
    monkeypatch.setattr(
        coordination_coordinator,
        "write_execution_checkpoint",
        interrupt_after_task_complete("tyre"),
    )

    with pytest.raises(RunInterrupted):
        asyncio.run(run_coordinated_tasks(
            run_id="wheel-resume",
            tasks=tasks,
            agents=[recorder],
            checkpoint_dir=checkpoint_dir,
        ))

    report = asyncio.run(run_coordinated_tasks(
        run_id="wheel-resume",
        tasks=motorcycle_front_wheel_plan(MOTORCYCLE_FRONT_WHEEL),
        agents=[recorder],
        checkpoint_dir=checkpoint_dir,
        resume=True,
    ))
    assert report.status == "success"
    assert recorder.call_order == ["tyre", "rim", "assembly_fit", "hub", "brake_discs"]
    assert recorder.call_order.count("tyre") == 1


def test_resume_rejects_unknown_checkpoint_event():
    tasks = retry_safe_chain()
    with pytest.raises(CheckpointRecoveryError, match="unknown_checkpoint_event"):
        validate_checkpoint_for_resume(
            {
                "run_id": "evt",
                "plan": build_plan_fingerprint(tasks),
                "event": {"kind": "future_event"},
                "outcomes": {},
            },
            tasks=tasks,
            run_id="evt",
        )


def test_fresh_run_rejects_existing_checkpoint_without_resume(tmp_path, monkeypatch):
    checkpoint_dir = tmp_path / "overwrite"
    tasks = retry_safe_chain()
    monkeypatch.setattr(
        coordination_coordinator,
        "write_execution_checkpoint",
        interrupt_after_task_complete("a"),
    )

    with pytest.raises(RunInterrupted):
        asyncio.run(run_coordinated_tasks(
            run_id="fresh",
            tasks=tasks,
            agents=[TaskCallLogAgent()],
            checkpoint_dir=checkpoint_dir,
        ))

    with pytest.raises(CheckpointRecoveryError, match="checkpoint_exists"):
        asyncio.run(run_coordinated_tasks(
            run_id="fresh",
            tasks=tasks,
            agents=[TaskCallLogAgent()],
            checkpoint_dir=checkpoint_dir,
        ))