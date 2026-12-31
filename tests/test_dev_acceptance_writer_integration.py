"""Git integration test for acceptance evidence TaskAgent."""
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from blender_agent.coordination.contracts import AgentExecutionContext, invoke_task_agent
from blender_agent.development.acceptance_prerequisites import run_tests_execution_result
from blender_agent.development.acceptance_observations import acceptance_observations
from blender_agent.development.agents.acceptance_writer import RecordAcceptanceAgent
from blender_agent.development.providers import standard_development_workflow_plan, workflow_task_from_plan

TOOLS = Path(__file__).resolve().parents[1] / "tools"
CLI = TOOLS / "development.py"


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def invoke_test(repo):
    proc = subprocess.run(
        [sys.executable, str(CLI), "test"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    return json.loads(proc.stdout)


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
    branch = "experiment-19c-acceptance"
    git(root, "switch", "-c", branch)
    criteria = ["graph ok", "agents ok"]
    path = root / f"docs/acceptance/{branch}.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"criteria": criteria}) + "\n", encoding="utf-8")
    git(root, "add", path)
    git(root, "commit", "-m", "checklist")
    (root / "work.py").write_text("value = 1\n")
    git(root, "add", "work.py")
    git(root, "commit", "-m", "implementation")
    return root, branch, criteria


def test_acceptance_writer_creates_current_evidence_in_git_repo(dev_repo):
    repo, branch, criteria = dev_repo
    test_report = invoke_test(repo)
    assert test_report["status"] == "ok"
    head = git(repo, "rev-parse", "HEAD")
    task = workflow_task_from_plan(standard_development_workflow_plan(branch), "record_acceptance")
    observed = {name: True for name in criteria}
    agent = RecordAcceptanceAgent(
        repo,
        observation_provider=lambda task, ctx: acceptance_observations(commit=head, criteria=observed),
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        task,
        AgentExecutionContext(
            "integration",
            completed={"run_tests": run_tests_execution_result(branch=branch, head=head)},
        ),
    ))
    assert result.status == "success"
    assert result.outputs["head"] == head
    assert result.outputs["acceptance_commit"] == head
    evidence = json.loads((repo / "output/evidence/acceptance.json").read_text(encoding="utf-8"))
    assert evidence["commit"] == head
    assert evidence["result"] == "passed"
    assert evidence["criteria"] == observed


def test_stale_observations_do_not_write_passing_acceptance_evidence(dev_repo):
    repo, branch, criteria = dev_repo
    test_report = invoke_test(repo)
    assert test_report["status"] == "ok"
    head = git(repo, "rev-parse", "HEAD")
    stale = git(repo, "rev-parse", "HEAD~1")
    task = workflow_task_from_plan(standard_development_workflow_plan(branch), "record_acceptance")
    observed = {name: True for name in criteria}
    agent = RecordAcceptanceAgent(
        repo,
        observation_provider=lambda task, ctx: acceptance_observations(commit=stale, criteria=observed),
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        task,
        AgentExecutionContext(
            "integration-stale",
            completed={"run_tests": run_tests_execution_result(branch=branch, head=head)},
        ),
    ))
    assert result.status == "failed"
    assert result.reason == "observations_stale"
    evidence_path = repo / "output/evidence/acceptance.json"
    assert not evidence_path.exists()