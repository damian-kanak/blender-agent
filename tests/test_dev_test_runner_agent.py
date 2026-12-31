"""Test runner TaskAgent (Experiment 19C stage C3.2)."""
import asyncio
from pathlib import Path

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult, invoke_task_agent
from blender_agent.development.providers import COMMIT_TASK_ID
from blender_agent.development.agents.test_runner import RunTestsAgent
from blender_agent.development.providers import standard_development_workflow_plan, workflow_task_from_plan
from blender_agent.planning.task_graph import TaskSpec

BRANCH = "experiment-19c-development-coordination"
HEAD = "da4e3d9e95ee972b6e9c8c187bca6171146086ba"
EVIDENCE_COMMIT = HEAD


def run_tests_task() -> TaskSpec:
    return workflow_task_from_plan(standard_development_workflow_plan(BRANCH), "run_tests")


def run_tests_context(run_id: str, *, branch: str = BRANCH, head: str = HEAD) -> AgentExecutionContext:
    return AgentExecutionContext(
        run_id,
        completed={
            COMMIT_TASK_ID: AgentExecutionResult(
                task_id=COMMIT_TASK_ID,
                status="success",
                agent_id="dev-commit",
                reason="committed",
                outputs={"branch": branch, "commit": head},
            )
        },
    )


def status_report(
    *,
    branch: str = BRANCH,
    head: str = HEAD,
    dirty: bool = False,
    issues=None,
    tests_evidence=None,
):
    evidence = tests_evidence or {
        "status": "current",
        "commit": EVIDENCE_COMMIT,
        "result": "passed",
    }
    return {
        "operation": "status",
        "status": "ok",
        "after": {
            "branch": branch,
            "commit": head,
            "dirty": dirty,
            "issues": list(issues or []),
            "evidence": {"tests": evidence},
        },
    }


def test_runner_succeeds_when_tests_pass_and_evidence_current(tmp_path: Path):
    calls = {"status": 0, "test": 0}

    def status_provider(**kwargs):
        calls["status"] += 1
        return status_report()

    def test_provider(_root):
        calls["test"] += 1
        return {
            "operation": "test",
            "status": "ok",
            "details": {"result": "passed", "exit_code": 0, "summary": "1 passed in 0.01s"},
        }

    agent = RunTestsAgent(tmp_path, status_provider=status_provider, test_provider=test_provider)
    result = asyncio.run(invoke_task_agent(agent, run_tests_task(), run_tests_context("dev-test")))
    assert result.status == "success"
    assert result.outputs["tests_evidence_commit"] == EVIDENCE_COMMIT
    assert result.outputs["verification"]["tests_passed"] is True
    assert calls == {"status": 2, "test": 1}


def test_runner_rejects_failed_test_command(tmp_path: Path):
    agent = RunTestsAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(),
        test_provider=lambda _root: {
            "operation": "test",
            "status": "failed",
            "details": {"result": "failed", "exit_code": 1, "summary": "1 failed"},
        },
    )
    result = asyncio.run(invoke_task_agent(agent, run_tests_task(), run_tests_context("r")))
    assert result.status == "failed"
    assert result.reason == "tests_failed"
    assert result.outputs["exit_code"] == 1


def test_runner_rejects_blocked_test(tmp_path: Path):
    agent = RunTestsAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(),
        test_provider=lambda _root: {
            "operation": "test",
            "status": "blocked",
            "reason": "dirty_worktree",
        },
    )
    result = asyncio.run(invoke_task_agent(agent, run_tests_task(), run_tests_context("r")))
    assert result.status == "failed"
    assert result.reason == "dirty_worktree"


def test_runner_rejects_stale_tests_evidence_after_run(tmp_path: Path):
    def status_provider(**kwargs):
        return status_report(
            tests_evidence={"status": "stale", "commit": "a" * 40, "result": "passed"},
        )

    agent = RunTestsAgent(
        tmp_path,
        status_provider=status_provider,
        test_provider=lambda _root: {
            "operation": "test",
            "status": "ok",
            "details": {"result": "passed", "exit_code": 0, "summary": "ok"},
        },
    )
    result = asyncio.run(invoke_task_agent(agent, run_tests_task(), run_tests_context("r")))
    assert result.status == "failed"
    assert result.reason == "tests_stale"


def test_runner_rejects_dirty_worktree_before_test(tmp_path: Path):
    agent = RunTestsAgent(
        tmp_path,
        status_provider=lambda **kwargs: status_report(dirty=True, issues=["dirty_worktree"]),
        test_provider=lambda _root: (_ for _ in ()).throw(AssertionError("test must not run")),
    )
    result = asyncio.run(invoke_task_agent(agent, run_tests_task(), run_tests_context("r")))
    assert result.status == "failed"
    assert result.reason == "dirty_worktree"


def test_runner_rejects_head_change_after_test(tmp_path: Path):
    seq = [
        status_report(head=HEAD),
        status_report(head="b" * 40),
    ]

    def status_provider(**kwargs):
        return seq.pop(0)

    agent = RunTestsAgent(
        tmp_path,
        status_provider=status_provider,
        test_provider=lambda _root: {
            "operation": "test",
            "status": "ok",
            "details": {"result": "passed", "exit_code": 0, "summary": "ok"},
        },
    )
    result = asyncio.run(invoke_task_agent(agent, run_tests_task(), run_tests_context("r")))
    assert result.status == "failed"
    assert result.reason == "head_changed"