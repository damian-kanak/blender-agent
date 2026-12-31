"""Git integration test for development test runner TaskAgent."""
import asyncio
import os
import subprocess
from pathlib import Path

import pytest

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult, invoke_task_agent
from blender_agent.development.agents.test_runner import RunTestsAgent
from blender_agent.development.providers import COMMIT_TASK_ID, standard_development_workflow_plan, workflow_task_from_plan

TOOLS = Path(__file__).resolve().parents[1] / "tools"


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


@pytest.fixture
def dev_repo(tmp_path, monkeypatch):
    for field in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{field}_NAME", "Fixture")
        monkeypatch.setenv(f"GIT_{field}_EMAIL", "fixture@example.org")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "init", "--bare", str(tmp_path / "origin"))
    git(root, "remote", "add", "origin", str(tmp_path / "origin"))
    (root / "tools").symlink_to(TOOLS, target_is_directory=True)
    (root / ".gitignore").write_text("output/\n__pycache__/\n.pytest_cache/\n")
    (root / "test_example.py").write_text("def test_example(): assert True\n")
    git(root, "add", ".")
    git(root, "commit", "-m", "base")
    git(root, "push", "-u", "origin", "main")
    branch = "experiment-19c-test-runner"
    git(root, "switch", "-c", branch)
    path = root / f"docs/acceptance/{branch}.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"criteria":["integration ok"]}\n', encoding="utf-8")
    git(root, "add", path)
    git(root, "commit", "-m", "checklist")
    git(root, "commit", "--allow-empty", "-m", "implementation placeholder")
    return root


def test_runner_runs_orchestrator_test_and_records_current_evidence(dev_repo):
    branch = "experiment-19c-test-runner"
    task = workflow_task_from_plan(standard_development_workflow_plan(branch), "run_tests")
    head_before = git(dev_repo, "rev-parse", "HEAD")

    agent = RunTestsAgent(dev_repo)
    context = AgentExecutionContext(
        "integration",
        completed={
            COMMIT_TASK_ID: AgentExecutionResult(
                task_id=COMMIT_TASK_ID,
                status="success",
                agent_id="dev-commit",
                reason="committed",
                outputs={"branch": branch, "commit": head_before},
            )
        },
    )
    result = asyncio.run(invoke_task_agent(agent, task, context))

    assert result.status == "success"
    assert result.outputs["head"] == head_before
    assert result.outputs["branch"] == branch
    assert result.outputs["tests_evidence_commit"] == head_before
    assert result.outputs["exit_code"] == 0
    assert result.outputs["verification"]["tests_evidence_current"] is True