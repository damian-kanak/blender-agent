"""Acceptance writer TaskAgent (Experiment 19C stage C3.3)."""
import asyncio
from pathlib import Path

import pytest

from blender_agent.coordination.contracts import AgentExecutionContext, invoke_task_agent
from blender_agent.development.acceptance_prerequisites import run_tests_execution_result
from blender_agent.development.acceptance_observations import acceptance_observations
from blender_agent.development.agents.acceptance_writer import RecordAcceptanceAgent
from blender_agent.development.providers import standard_development_workflow_plan, workflow_task_from_plan
from blender_agent.planning.task_graph import TaskSpec

BRANCH = "experiment-19c-development-coordination"
HEAD = "da4e3d9e95ee972b6e9c8c187bca6171146086ba"
STALE_HEAD = "b" * 40
MAIN = "cf7744d65918963dddcefee39cd5af92e43f31fb"
CHECKLIST = f"docs/acceptance/{BRANCH}.json"
CRITERIA = ["Development task graph model", "Orchestrator-backed development agents"]


def acceptance_task() -> TaskSpec:
    return workflow_task_from_plan(standard_development_workflow_plan(BRANCH), "record_acceptance")


def acceptance_context(run_id: str, *, head: str = HEAD, branch: str = BRANCH) -> AgentExecutionContext:
    return AgentExecutionContext(
        run_id,
        completed={"run_tests": run_tests_execution_result(branch=branch, head=head)},
    )


def status_report(
    *,
    branch: str = BRANCH,
    head: str = HEAD,
    dirty: bool = False,
    issues=None,
    tests_evidence=None,
    acceptance_evidence=None,
):
    tests_evidence = tests_evidence or {
        "status": "current",
        "commit": head,
        "result": "passed",
    }
    acceptance_evidence = acceptance_evidence or {"status": "missing"}
    return {
        "operation": "status",
        "status": "ok",
        "after": {
            "branch": branch,
            "commit": head,
            "dirty": dirty,
            "issues": list(issues or []),
            "evidence": {
                "tests": tests_evidence,
                "acceptance": acceptance_evidence,
            },
        },
    }


def checklist_info():
    return {
        "checklist_commit": "a" * 40,
        "criteria": CRITERIA,
        "checklist_path": CHECKLIST,
        "spec": {"criteria": CRITERIA},
    }


def observations(*, commit: str = HEAD, **criteria_overrides: bool):
    criteria = {name: True for name in CRITERIA}
    criteria.update(criteria_overrides)
    return acceptance_observations(commit=commit, criteria=criteria)


def test_acceptance_writer_records_explicit_observations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    calls = {"status": 0, "write": 0}
    criteria_record = {name: True for name in CRITERIA}
    seq = [
        status_report(),
        status_report(
            acceptance_evidence={"status": "current", "commit": HEAD, "result": "passed"},
        ),
    ]

    def status_provider(**kwargs):
        calls["status"] += 1
        return seq.pop(0)

    agent = RecordAcceptanceAgent(
        tmp_path,
        status_provider=status_provider,
        checklist_verifier=lambda *a, **k: checklist_info(),
        main_resolver=lambda _root: MAIN,
        observation_provider=lambda task, ctx: observations(),
    )

    def track_write(*args, **kwargs):
        calls["write"] += 1

    monkeypatch.setattr(
        "blender_agent.development.agents.acceptance_writer.write_acceptance_evidence",
        track_write,
    )
    monkeypatch.setattr(
        "blender_agent.development.agents.acceptance_writer.verify_recorded_acceptance",
        lambda *a, **k: {"acceptance_commit": HEAD, "criteria": criteria_record},
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        acceptance_task(),
        acceptance_context("dev-acc", head=HEAD),
    ))
    assert result.status == "success"
    assert result.outputs["acceptance_commit"] == HEAD
    assert calls["write"] == 1
    assert calls["status"] == 2


def test_acceptance_writer_requires_explicit_observation_provider(tmp_path: Path):
    agent = RecordAcceptanceAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(),
        checklist_verifier=lambda *a, **k: checklist_info(),
        main_resolver=lambda _root: MAIN,
    )
    feedback = observations()
    result = asyncio.run(invoke_task_agent(
        agent,
        acceptance_task(),
        acceptance_context("r", head=HEAD),
    ))
    assert result.status == "failed"
    assert result.reason == "observation_provider_required"


def test_acceptance_writer_ignores_verification_feedback_without_provider(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    writes = []

    def track_write(*args, **kwargs):
        writes.append(True)

    monkeypatch.setattr(
        "blender_agent.development.agents.acceptance_writer.write_acceptance_evidence",
        track_write,
    )
    agent = RecordAcceptanceAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(),
        checklist_verifier=lambda *a, **k: checklist_info(),
        main_resolver=lambda _root: MAIN,
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        acceptance_task(),
        acceptance_context("r", head=HEAD),
    ))
    assert result.status == "failed"
    assert result.reason == "observation_provider_required"
    assert writes == []


def test_acceptance_writer_rejects_stale_observation_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    writes = []

    def track_write(*args, **kwargs):
        writes.append(True)

    monkeypatch.setattr(
        "blender_agent.development.agents.acceptance_writer.write_acceptance_evidence",
        track_write,
    )
    agent = RecordAcceptanceAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(),
        checklist_verifier=lambda *a, **k: checklist_info(),
        main_resolver=lambda _root: MAIN,
        observation_provider=lambda task, ctx: observations(commit=STALE_HEAD),
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        acceptance_task(),
        acceptance_context("r", head=HEAD),
    ))
    assert result.status == "failed"
    assert result.reason == "observations_stale"
    assert writes == []


def test_acceptance_writer_rejects_stale_tests_evidence(tmp_path: Path):
    agent = RecordAcceptanceAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(
            tests_evidence={"status": "stale", "commit": STALE_HEAD, "result": "passed"},
        ),
        checklist_verifier=lambda *a, **k: checklist_info(),
        main_resolver=lambda _root: MAIN,
        observation_provider=lambda task, ctx: observations(),
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        acceptance_task(),
        acceptance_context("r", head=HEAD),
    ))
    assert result.status == "failed"
    assert result.reason == "tests_stale"


def test_acceptance_writer_rejects_incomplete_observations(tmp_path: Path):
    agent = RecordAcceptanceAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(),
        checklist_verifier=lambda *a, **k: checklist_info(),
        main_resolver=lambda _root: MAIN,
        observation_provider=lambda task, ctx: acceptance_observations(
            commit=HEAD,
            criteria={CRITERIA[0]: True},
        ),
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        acceptance_task(),
        acceptance_context("r", head=HEAD),
    ))
    assert result.status == "failed"
    assert result.reason == "acceptance_criteria_incomplete"


def test_acceptance_writer_rejects_failed_observations(tmp_path: Path):
    agent = RecordAcceptanceAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(),
        checklist_verifier=lambda *a, **k: checklist_info(),
        main_resolver=lambda _root: MAIN,
        observation_provider=lambda task, ctx: observations(**{CRITERIA[1]: False}),
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        acceptance_task(),
        acceptance_context("r", head=HEAD),
    ))
    assert result.status == "failed"
    assert result.reason == "acceptance_verification_failed"


def test_acceptance_writer_rejects_stale_acceptance_after_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    seq = [
        status_report(),
        status_report(
            acceptance_evidence={"status": "stale", "commit": "c" * 40, "result": "passed"},
        ),
    ]

    def status_provider(**kwargs):
        return seq.pop(0)

    agent = RecordAcceptanceAgent(
        tmp_path,
        status_provider=status_provider,
        checklist_verifier=lambda *a, **k: checklist_info(),
        main_resolver=lambda _root: MAIN,
        observation_provider=lambda task, ctx: observations(),
    )
    monkeypatch.setattr(
        "blender_agent.development.agents.acceptance_writer.write_acceptance_evidence",
        lambda *a, **k: None,
    )
    monkeypatch.setattr(
        "blender_agent.development.agents.acceptance_writer.verify_recorded_acceptance",
        lambda *a, **k: {"acceptance_commit": HEAD, "criteria": {name: True for name in CRITERIA}},
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        acceptance_task(),
        acceptance_context("r", head=HEAD),
    ))
    assert result.status == "failed"
    assert result.reason == "acceptance_stale"


def test_acceptance_writer_requires_verified_run_tests_stage(tmp_path: Path):
    agent = RecordAcceptanceAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(),
        checklist_verifier=lambda *a, **k: checklist_info(),
        main_resolver=lambda _root: MAIN,
        observation_provider=lambda task, ctx: observations(),
    )
    result = asyncio.run(invoke_task_agent(agent, acceptance_task(), AgentExecutionContext("r")))
    assert result.status == "failed"
    assert result.reason == "prior_stage_missing"