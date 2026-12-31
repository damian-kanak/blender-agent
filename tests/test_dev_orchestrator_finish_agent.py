"""Orchestrator finish TaskAgent (Experiment 19C stage C5.5)."""
import asyncio
from pathlib import Path

from blender_agent.coordination.contracts import AgentExecutionContext, invoke_task_agent
from blender_agent.development.agents.orchestrator_finish import OrchestratorFinishAgent
from blender_agent.development.finish_prerequisites import record_acceptance_execution_result
from blender_agent.development.providers import standard_development_workflow_plan, workflow_task_from_plan

BRANCH = "experiment-19c-development-coordination"
HEAD = "da4e3d9e95ee972b6e9c8c187bca6171146086ba"
PR_NUMBER = 15


def finish_task():
    return workflow_task_from_plan(standard_development_workflow_plan(BRANCH), "orchestrator_finish")


def status_report(
    *,
    branch: str = BRANCH,
    head: str = HEAD,
    dirty: bool = False,
    issues=None,
    tests_evidence=None,
    acceptance_evidence=None,
    pr=None,
):
    tests_evidence = tests_evidence or {
        "status": "current",
        "commit": head,
        "result": "passed",
    }
    acceptance_evidence = acceptance_evidence or {
        "status": "current",
        "commit": head,
        "result": "passed",
    }
    pr = pr or {
        "status": "open",
        "number": PR_NUMBER,
        "matches_head": True,
        "base": "main",
        "draft": False,
        "review": None,
        "commit": head,
        "url": "https://example.test/pr/15",
    }
    return {
        "operation": "status",
        "status": "ok",
        "after": {
            "branch": branch,
            "commit": head,
            "dirty": dirty,
            "issues": list(issues or []),
            "remote": {
                "status": "synced",
                "remote": "origin",
                "branch": branch,
                "commit": head,
            },
            "pr": pr,
            "evidence": {
                "tests": tests_evidence,
                "acceptance": acceptance_evidence,
            },
        },
    }


def finish_context(run_id: str, *, head: str = HEAD, branch: str = BRANCH) -> AgentExecutionContext:
    return AgentExecutionContext(
        run_id,
        completed={"record_acceptance": record_acceptance_execution_result(branch=branch, head=head)},
    )


def awaiting_finish_report(*, head: str = HEAD, pr_number: int = PR_NUMBER):
    return {
        "operation": "finish",
        "status": "awaiting_approval",
        "details": {
            "commit": head,
            "pr": pr_number,
            "approval_required": "merge",
            "merge_by": "human_owner",
            "criteria": ["Development task graph model"],
            "base": "a" * 40,
        },
    }


def test_finish_agent_accepted_awaiting_approval_with_simulated_pr(tmp_path: Path):
    calls = {"finish": 0}

    def finish_provider(_root):
        calls["finish"] += 1
        return awaiting_finish_report()

    agent = OrchestratorFinishAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(),
        finish_provider=finish_provider,
    )
    result = asyncio.run(invoke_task_agent(agent, finish_task(), finish_context("finish-ok")))
    assert result.status == "success"
    assert result.reason == "finish_awaiting_approval"
    assert result.outputs["finish_status"] == "awaiting_approval"
    assert result.outputs["pr_number"] == PR_NUMBER
    assert result.outputs["tested_sha"] == HEAD
    assert result.outputs["blockers"] == []
    assert result.outputs["verification"]["finish_ready"] is True
    assert calls["finish"] == 1


def test_finish_agent_rejects_blocked_orchestrator_result(tmp_path: Path):
    agent = OrchestratorFinishAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(),
        finish_provider=lambda _root: {
            "operation": "finish",
            "status": "blocked",
            "reason": "matching_open_pr_required",
        },
    )
    result = asyncio.run(invoke_task_agent(agent, finish_task(), finish_context("finish-blocked")))
    assert result.status == "failed"
    assert result.reason == "matching_open_pr_required"
    assert result.outputs["finish_status"] == "blocked"


def test_finish_agent_rejects_non_awaiting_success_status(tmp_path: Path):
    agent = OrchestratorFinishAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(),
        finish_provider=lambda _root: {"operation": "finish", "status": "ok", "details": {}},
    )
    result = asyncio.run(invoke_task_agent(agent, finish_task(), finish_context("finish-ok-status")))
    assert result.status == "failed"
    assert result.reason == "finish_ok"


def test_finish_agent_requires_current_acceptance_at_head(tmp_path: Path):
    agent = OrchestratorFinishAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(
            acceptance_evidence={"status": "stale", "commit": "b" * 40, "result": "passed"},
        ),
        finish_provider=lambda _root: awaiting_finish_report(),
    )
    result = asyncio.run(invoke_task_agent(agent, finish_task(), finish_context("finish-stale")))
    assert result.status == "failed"
    assert result.reason == "acceptance_stale"


def test_finish_agent_requires_record_acceptance_dependency(tmp_path: Path):
    agent = OrchestratorFinishAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(),
        finish_provider=lambda _root: awaiting_finish_report(),
    )
    result = asyncio.run(invoke_task_agent(agent, finish_task(), AgentExecutionContext("finish-missing")))
    assert result.status == "failed"
    assert result.reason == "prior_stage_missing"


def test_finish_agent_rejects_finish_details_commit_mismatch(tmp_path: Path):
    agent = OrchestratorFinishAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(),
        finish_provider=lambda _root: awaiting_finish_report(head="c" * 40),
    )
    result = asyncio.run(invoke_task_agent(agent, finish_task(), finish_context("finish-mismatch")))
    assert result.status == "failed"
    assert result.reason == "finish_commit_mismatch"