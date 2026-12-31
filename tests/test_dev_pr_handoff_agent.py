"""PR handoff TaskAgent (Experiment 19C stage C5.6)."""
import asyncio
from pathlib import Path

from blender_agent.coordination.contracts import AgentExecutionContext, invoke_task_agent
from blender_agent.development.agents.handoff import PrHandoffAgent
from blender_agent.development.handoff_prerequisites import orchestrator_finish_execution_result
from blender_agent.development.providers import standard_development_workflow_plan, workflow_task_from_plan

BRANCH = "experiment-19c-development-coordination"
HEAD = "da4e3d9e95ee972b6e9c8c187bca6171146086ba"
PR_NUMBER = 15
PR_URL = "https://github.com/damian-kanak/blender-agent/pull/15"


def handoff_task():
    return workflow_task_from_plan(standard_development_workflow_plan(BRANCH), "pr_handoff")


def status_report(
    *,
    branch: str = BRANCH,
    head: str = HEAD,
    pr=None,
    issues=None,
    evidence=None,
):
    pr = pr or {
        "status": "open",
        "number": PR_NUMBER,
        "matches_head": True,
        "base": "main",
        "draft": False,
        "review": None,
        "commit": head,
        "url": PR_URL,
    }
    evidence = evidence or {
        "tests": {"status": "current", "commit": head, "result": "passed"},
        "acceptance": {"status": "current", "commit": head, "result": "passed"},
    }
    return {
        "operation": "status",
        "status": "ok",
        "after": {
            "branch": branch,
            "commit": head,
            "dirty": False,
            "issues": list(issues or []),
            "remote": {
                "status": "synced",
                "remote": "origin",
                "branch": branch,
                "commit": head,
            },
            "pr": pr,
            "evidence": evidence,
        },
    }


def handoff_context(run_id: str, *, head: str = HEAD, branch: str = BRANCH) -> AgentExecutionContext:
    return AgentExecutionContext(
        run_id,
        completed={
            "orchestrator_finish": orchestrator_finish_execution_result(
                branch=branch,
                head=head,
                pr_number=PR_NUMBER,
            )
        },
    )


def test_pr_handoff_returns_url_sha_approval_and_empty_blockers(tmp_path: Path):
    agent = PrHandoffAgent(tmp_path, status_provider=lambda **kwargs: status_report())
    result = asyncio.run(invoke_task_agent(agent, handoff_task(), handoff_context("handoff-ok")))
    assert result.status == "success"
    assert result.reason == "handoff_complete"
    assert result.outputs["pr_url"] == PR_URL
    assert result.outputs["tested_sha"] == HEAD
    assert result.outputs["approval_status"]["finish_status"] == "awaiting_approval"
    assert result.outputs["approval_status"]["approval_required"] == "merge"
    assert result.outputs["blockers"] == []
    assert result.outputs["verification"]["handoff_complete"] is True


def test_pr_handoff_rejects_missing_pr(tmp_path: Path):
    agent = PrHandoffAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(pr={"status": "none"}),
    )
    result = asyncio.run(invoke_task_agent(agent, handoff_task(), handoff_context("handoff-no-pr")))
    assert result.status == "failed"
    assert result.reason == "matching_open_pr_required"


def test_pr_handoff_rejects_pr_commit_mismatch(tmp_path: Path):
    agent = PrHandoffAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(
            pr={
                "status": "open",
                "number": PR_NUMBER,
                "matches_head": True,
                "base": "main",
                "draft": False,
                "review": None,
                "commit": "f" * 40,
                "url": PR_URL,
            }
        ),
    )
    result = asyncio.run(invoke_task_agent(agent, handoff_task(), handoff_context("handoff-mismatch")))
    assert result.status == "failed"
    assert result.reason == "pr_commit_mismatch"


def test_pr_handoff_requires_orchestrator_finish_dependency(tmp_path: Path):
    agent = PrHandoffAgent(tmp_path, status_provider=lambda **kwargs: status_report())
    result = asyncio.run(invoke_task_agent(agent, handoff_task(), AgentExecutionContext("handoff-missing")))
    assert result.status == "failed"
    assert result.reason == "prior_stage_missing"


def test_regression_handoff_uses_online_inspection(tmp_path: Path):
    calls: list[bool] = []

    def tracking_provider(**kwargs):
        calls.append(kwargs.get("online", False))
        return status_report()

    agent = PrHandoffAgent(tmp_path, status_provider=tracking_provider)
    asyncio.run(invoke_task_agent(agent, handoff_task(), handoff_context("handoff-online")))
    assert calls == [True]


def test_regression_handoff_rejects_pr_not_verified_by_finish(tmp_path: Path):
    agent = PrHandoffAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(
            pr={
                "status": "open",
                "number": 99,
                "matches_head": True,
                "base": "main",
                "draft": False,
                "review": None,
                "commit": HEAD,
                "url": "https://example.test/pr/99",
            }
        ),
    )
    result = asyncio.run(invoke_task_agent(agent, handoff_task(), handoff_context("handoff-wrong-pr")))
    assert result.status == "failed"
    assert result.reason == "finish_pr_mismatch"


def test_regression_handoff_rejects_not_checked_pr_without_online_open_pr(tmp_path: Path):
    agent = PrHandoffAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(pr={"status": "not_checked"}),
    )
    result = asyncio.run(invoke_task_agent(agent, handoff_task(), handoff_context("handoff-not-checked")))
    assert result.status == "failed"
    assert result.reason == "matching_open_pr_required"


def test_regression_handoff_fails_when_blockers_present(tmp_path: Path):
    agent = PrHandoffAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(
            issues=["acceptance_stale"],
            evidence={
                "tests": {"status": "current", "commit": HEAD, "result": "passed"},
                "acceptance": {"status": "stale", "commit": "b" * 40, "result": "passed"},
            },
        ),
    )
    result = asyncio.run(invoke_task_agent(agent, handoff_task(), handoff_context("handoff-blocked")))
    assert result.status == "failed"
    assert result.reason == "handoff_blockers_present"
    assert "acceptance_stale" in result.outputs["blockers"]


def test_regression_handoff_ignores_missing_pr_evidence_for_non_modelling(tmp_path: Path):
    checklist_dir = tmp_path / "docs" / "acceptance"
    checklist_dir.mkdir(parents=True)
    (checklist_dir / f"{BRANCH}.json").write_text(
        '{"modelling_experiment": false, "criteria": ["c1"]}\n',
        encoding="utf-8",
    )
    agent = PrHandoffAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(
            evidence={
                "tests": {"status": "current", "commit": HEAD, "result": "passed"},
                "acceptance": {"status": "current", "commit": HEAD, "result": "passed"},
                "pr_evidence": {"status": "missing"},
            },
        ),
    )
    result = asyncio.run(invoke_task_agent(agent, handoff_task(), handoff_context("handoff-no-pr-evidence")))
    assert result.status == "success"
    assert result.outputs["blockers"] == []