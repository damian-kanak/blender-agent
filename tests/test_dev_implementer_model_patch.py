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


def test_failed_model_patch_preserves_settled_cost_in_outputs(git_repo, tmp_path):
    head = git(git_repo, "rev-parse", "HEAD")
    model_provider, _mock_provider = patch_stack(tmp_path, text="not a patch")
    agent = ImplementerAgent(
        git_repo,
        status_provider=lambda **kwargs: status_report(head=head),
        model_patch_provider=model_provider,
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        model_task(),
        implement_context("model-cost", git_repo),
    ))
    assert result.status == "failed"
    assert result.reason == "invalid_patch"
    assert result.outputs["patch_generation"]["paid_responses"] == 1
    assert Decimal(result.outputs["patch_generation"]["settled_cost_usd"]) > 0


def test_model_task_without_model_provider_fails_without_predefined_fallback(git_repo, tmp_path):
    head = git(git_repo, "rev-parse", "HEAD")

    def forbidden_patch_provider(task, context):
        raise AssertionError("predefined patch provider must not run for model tasks")

    agent = ImplementerAgent(
        git_repo,
        status_provider=lambda **kwargs: status_report(head=head),
        patch_provider=forbidden_patch_provider,
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        model_task(),
        implement_context("missing-model", git_repo),
    ))
    assert result.status == "failed"
    assert result.reason == "model_patch_provider_required"
    assert "patch_generation" not in result.outputs


def test_head_change_during_model_generation_blocks_apply(git_repo, tmp_path):
    original_head = git(git_repo, "rev-parse", "HEAD")
    model_provider, mock_provider = patch_stack(tmp_path, text=app_patch())
    inner_generate = model_provider.generate_patch

    async def generate_with_head_drift(*args, **kwargs):
        git(git_repo, "commit", "--allow-empty", "-m", "drift")
        return await inner_generate(*args, **kwargs)

    model_provider.generate_patch = generate_with_head_drift

    agent = ImplementerAgent(
        git_repo,
        status_provider=lambda **kwargs: status_report(
            head=git(git_repo, "rev-parse", "HEAD"),
        ),
        model_patch_provider=model_provider,
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        model_task(),
        implement_context("head-drift", git_repo),
    ))
    assert result.status == "failed"
    assert result.reason == "head_changed_during_patch_generation"
    assert (git_repo / "src" / "app.py").read_text(encoding="utf-8") == "print('hello')\n"
    assert result.outputs["patch_generation"]["paid_responses"] == 1
    mock_provider.generate.assert_awaited_once()


def test_branch_change_during_model_generation_blocks_apply(git_repo, tmp_path):
    git(git_repo, "branch", "other-branch")
    model_provider, mock_provider = patch_stack(tmp_path, text=app_patch())
    inner_generate = model_provider.generate_patch

    async def generate_with_branch_drift(*args, **kwargs):
        git(git_repo, "switch", "other-branch")
        return await inner_generate(*args, **kwargs)

    model_provider.generate_patch = generate_with_branch_drift

    agent = ImplementerAgent(
        git_repo,
        status_provider=lambda **kwargs: {
            "operation": "status",
            "status": "ok",
            "after": {
                "branch": git(git_repo, "rev-parse", "--abbrev-ref", "HEAD"),
                "commit": git(git_repo, "rev-parse", "HEAD"),
                "dirty": False,
                "issues": [],
            },
        },
        model_patch_provider=model_provider,
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        model_task(),
        implement_context("branch-drift", git_repo),
    ))
    assert result.status == "failed"
    assert result.reason == "branch_changed_during_patch_generation"
    assert (git_repo / "src" / "app.py").read_text(encoding="utf-8") == "print('hello')\n"
    assert result.outputs["patch_generation"]["paid_responses"] == 1
    mock_provider.generate.assert_awaited_once()


def test_source_change_during_model_generation_blocks_apply(git_repo, tmp_path):
    head = git(git_repo, "rev-parse", "HEAD")
    model_provider, mock_provider = patch_stack(tmp_path, text=app_patch())
    repo = git_repo

    async def generate_with_source_tamper(_self, context, *, repo_root, allowed_paths, max_loc_delta):
        patch_text, inspection = await ModelPatchProvider.generate_patch(
            model_provider,
            context,
            repo_root=repo_root,
            allowed_paths=allowed_paths,
            max_loc_delta=max_loc_delta,
        )
        (repo / "src" / "app.py").write_text("print('tampered')\n", encoding="utf-8")
        return patch_text, inspection

    model_provider.generate_patch = generate_with_source_tamper.__get__(
        model_provider,
        ModelPatchProvider,
    )

    agent = ImplementerAgent(
        git_repo,
        status_provider=lambda **kwargs: status_report(head=head),
        model_patch_provider=model_provider,
    )
    result = asyncio.run(invoke_task_agent(
        agent,
        model_task(),
        implement_context("source-drift", git_repo),
    ))
    assert result.status == "failed"
    assert result.reason == "source_fingerprint_changed"
    assert "world" not in (git_repo / "src" / "app.py").read_text(encoding="utf-8")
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
    assert result.outputs["patch_generation"]["paid_responses"] == 1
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