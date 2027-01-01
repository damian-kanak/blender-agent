"""Implementer integration with model-backed patch provider (Experiment 20A stage A3)."""
import asyncio
import os
import subprocess
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from blender_agent.budget.ledger import SpendingLedger
from blender_agent.budget.pricing import ModelPricing
from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult, invoke_task_agent
from blender_agent.development.agents.implementer import ImplementerAgent
from blender_agent.development.patch_provider import ModelPatchProvider, development_pricing_preflight
from blender_agent.development.providers import (
    IMPLEMENTER_TASK_ID,
    standard_development_workflow_plan,
    workflow_task_from_plan,
)
from blender_agent.llm.gateway import ModelGateway, ModelResponse
from blender_agent.planning.task_graph import TaskSpec


BRANCH = "experiment-20a-intelligent-implementer"


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


@pytest.fixture
def git_repo(tmp_path, monkeypatch):
    for field in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{field}_NAME", "Fixture")
        monkeypatch.setenv(f"GIT_{field}_EMAIL", "fixture@example.org")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-b", BRANCH)
    src = root / "src"
    src.mkdir()
    (src / "app.py").write_text("print('hello')\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "base")
    path = root / f"docs/acceptance/{BRANCH}.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"criteria":["patch ok"]}\n', encoding="utf-8")
    git(root, "add", path)
    git(root, "commit", "-m", "checklist")
    return root


def app_patch() -> str:
    return (
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1 +1 @@\n"
        "-print('hello')\n"
        "+print('world')\n"
    )


def model_task() -> TaskSpec:
    base = workflow_task_from_plan(standard_development_workflow_plan(BRANCH), IMPLEMENTER_TASK_ID)
    return TaskSpec(
        task_id=base.task_id,
        kind=base.kind,
        component=base.component,
        instruction="Change greeting to world",
        dependencies=base.dependencies,
        specification={
            "allowed_paths": ["src/"],
            "max_loc_delta": 20,
            "source_files": ["src/app.py"],
            "max_context_bytes": 10_000,
        },
        verification_criteria=base.verification_criteria,
    )


def implement_context(run_id: str, git_repo: Path) -> AgentExecutionContext:
    head = git(git_repo, "rev-parse", "HEAD")
    return AgentExecutionContext(
        run_id,
        completed={
            "scope_plan": AgentExecutionResult(
                task_id="scope_plan",
                status="success",
                agent_id="dev-scope-planner",
                reason="plan_validated",
                outputs={"branch": BRANCH, "head": head, "plan_id": "standard-dev-workflow"},
            )
        },
    )


def status_report(*, head: str):
    return {
        "operation": "status",
        "status": "ok",
        "after": {"branch": BRANCH, "commit": head, "dirty": False, "issues": []},
    }


def patch_stack(tmp_path, *, text: str):
    provider = SimpleNamespace(
        generate=AsyncMock(return_value=ModelResponse(text, 30, 80)),
    )
    pricing = ModelPricing(Decimal("2"), Decimal("10"))
    ledger = SpendingLedger(tmp_path / "implementer-patch.db")
    gateway = ModelGateway(provider, ledger, pricing, model="fake-patch", limit=Decimal("1"))
    model_provider = ModelPatchProvider(
        gateway,
        approve=lambda _question: True,
        preflight=development_pricing_preflight(gateway),
    )
    return model_provider, provider


def test_model_patch_implementer_applies_without_predefined_provider(git_repo, tmp_path):
    head = git(git_repo, "rev-parse", "HEAD")
    model_provider, mock_provider = patch_stack(tmp_path, text=app_patch())
    agent = ImplementerAgent(
        git_repo,
        status_provider=lambda **kwargs: status_report(head=head),
        model_patch_provider=model_provider,
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        model_task(),
        implement_context("model-apply", git_repo),
    ))
    assert result.status == "success"
    assert result.reason == "patch_applied"
    assert (git_repo / "src" / "app.py").read_text(encoding="utf-8") == "print('world')\n"
    assert git(git_repo, "rev-parse", "HEAD") == head
    assert result.outputs["patch_generation"]["paid_responses"] == 1
    mock_provider.generate.assert_awaited_once()


def test_invalid_model_patch_rejected_without_mutation(git_repo, tmp_path):
    head = git(git_repo, "rev-parse", "HEAD")
    original = (git_repo / "src" / "app.py").read_text(encoding="utf-8")
    model_provider, mock_provider = patch_stack(tmp_path, text="not a patch")
    agent = ImplementerAgent(
        git_repo,
        status_provider=lambda **kwargs: status_report(head=head),
        model_patch_provider=model_provider,
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        model_task(),
        implement_context("model-reject", git_repo),
    ))
    assert result.status == "failed"
    assert result.reason == "invalid_patch"
    assert (git_repo / "src" / "app.py").read_text(encoding="utf-8") == original
    assert git(git_repo, "rev-parse", "HEAD") == head
    assert git(git_repo, "status", "--porcelain") == ""
    assert model_provider.patch_usage()["paid_responses"] == 1
    mock_provider.generate.assert_awaited_once()


def test_predefined_patch_provider_still_used_without_source_files(git_repo, tmp_path):
    head = git(git_repo, "rev-parse", "HEAD")
    model_provider, mock_provider = patch_stack(tmp_path, text=app_patch())
    base = workflow_task_from_plan(standard_development_workflow_plan(BRANCH), IMPLEMENTER_TASK_ID)
    task = TaskSpec(
        task_id=base.task_id,
        kind=base.kind,
        component=base.component,
        instruction=base.instruction,
        dependencies=base.dependencies,
        specification={"allowed_paths": ["src/"], "max_loc_delta": 20},
        verification_criteria=base.verification_criteria,
    )
    agent = ImplementerAgent(
        git_repo,
        status_provider=lambda **kwargs: status_report(head=head),
        patch_provider=lambda task, context: app_patch(),
        model_patch_provider=model_provider,
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        task,
        implement_context("predefined", git_repo),
    ))
    assert result.status == "success"
    assert (git_repo / "src" / "app.py").read_text(encoding="utf-8") == "print('world')\n"
    mock_provider.generate.assert_not_called()