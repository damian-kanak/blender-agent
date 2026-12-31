"""Acceptance writer TaskAgent (Experiment 19C stage C3.3)."""
import asyncio
from pathlib import Path

import pytest

from blender_agent.coordination.contracts import AgentExecutionContext, invoke_task_agent
from blender_agent.development.agents.acceptance_writer import RecordAcceptanceAgent
from blender_agent.development.providers import standard_development_workflow_plan
from blender_agent.planning.task_graph import TaskSpec

BRANCH = "experiment-19c-development-coordination"
HEAD = "da4e3d9e95ee972b6e9c8c187bca6171146086ba"
MAIN = "cf7744d65918963dddcefee39cd5af92e43f31fb"
CHECKLIST = f"docs/acceptance/{BRANCH}.json"
CRITERIA = ["Development task graph model", "Orchestrator-backed development agents"]


def acceptance_task() -> TaskSpec:
    return standard_development_workflow_plan(BRANCH)[4]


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


def observations(**overrides: bool):
    base = {name: True for name in CRITERIA}
    base.update(overrides)
    return base


def test_acceptance_writer_records_explicit_observations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    calls = {"status": 0, "write": 0}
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
        lambda *a, **k: {"acceptance_commit": HEAD, "criteria": observations()},
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        acceptance_task(),
        AgentExecutionContext("dev-acc", verification_feedback={"observed_criteria": observations()}),
    ))
    assert result.status == "success"
    assert result.outputs["acceptance_commit"] == HEAD
    assert calls["write"] == 1
    assert calls["status"] == 2


def test_acceptance_writer_does_not_infer_from_passing_tests(tmp_path: Path):
    writes = []

    agent = RecordAcceptanceAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(),
        checklist_verifier=lambda *a, **k: checklist_info(),
        main_resolver=lambda _root: MAIN,
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        acceptance_task(),
        AgentExecutionContext("r"),
    ))
    assert result.status == "failed"
    assert result.reason == "observed_criteria_missing"
    assert writes == []


def test_acceptance_writer_rejects_stale_tests_evidence(tmp_path: Path):
    agent = RecordAcceptanceAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(
            tests_evidence={"status": "stale", "commit": "b" * 40, "result": "passed"},
        ),
        checklist_verifier=lambda *a, **k: checklist_info(),
        main_resolver=lambda _root: MAIN,
        observation_provider=lambda task, ctx: observations(),
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        acceptance_task(),
        AgentExecutionContext("r", verification_feedback={"observed_criteria": observations()}),
    ))
    assert result.status == "failed"
    assert result.reason == "tests_stale"


def test_acceptance_writer_rejects_incomplete_observations(tmp_path: Path):
    agent = RecordAcceptanceAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(),
        checklist_verifier=lambda *a, **k: checklist_info(),
        main_resolver=lambda _root: MAIN,
        observation_provider=lambda task, ctx: {CRITERIA[0]: True},
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        acceptance_task(),
        AgentExecutionContext("r", verification_feedback={"observed_criteria": {CRITERIA[0]: True}}),
    ))
    assert result.status == "failed"
    assert result.reason == "acceptance_criteria_incomplete"


def test_acceptance_writer_rejects_failed_observations(tmp_path: Path):
    observed = observations(**{CRITERIA[1]: False})
    agent = RecordAcceptanceAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(),
        checklist_verifier=lambda *a, **k: checklist_info(),
        main_resolver=lambda _root: MAIN,
        observation_provider=lambda task, ctx: observed,
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        acceptance_task(),
        AgentExecutionContext("r", verification_feedback={"observed_criteria": observed}),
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
        lambda *a, **k: {"acceptance_commit": HEAD, "criteria": observations()},
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        acceptance_task(),
        AgentExecutionContext("r", verification_feedback={"observed_criteria": observations()}),
    ))
    assert result.status == "failed"
    assert result.reason == "acceptance_stale"