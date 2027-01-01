"""Model patch diagnostics persistence (Experiment 20A A5.2)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from blender_agent.budget.ledger import SpendingLedger
from blender_agent.budget.pricing import ModelPricing
from blender_agent.development.implementation_context import build_bounded_implementation_context
from blender_agent.development.model_patch_diagnostics import redact_sensitive_text, write_model_patch_diagnostics
from blender_agent.development.patch_provider import ModelPatchProvider, build_patch_prompt, development_pricing_preflight
from blender_agent.development.specifications import DevelopmentError
from blender_agent.llm.gateway import ModelGateway, ModelResponse


def test_redact_sensitive_text_masks_keys():
    raw = "diff --git a/x b/x\n+sk-" + "a" * 30 + "\n+ghp_" + "b" * 30
    redacted = redact_sensitive_text(raw)
    assert "sk-" not in redacted
    assert "ghp_" not in redacted
    assert "REDACTED" in redacted


def test_build_patch_prompt_requires_unified_diff_format(git_repo: Path):
    context = build_bounded_implementation_context(
        git_repo,
        instruction="Change app",
        source_files=["src/app.py"],
        max_total_bytes=10_000,
    )
    prompt = build_patch_prompt(context)
    assert "diff --git a/" in prompt
    assert "@@ hunk" in prompt or "@@ hunk headers" in prompt


@pytest.fixture
def git_repo(tmp_path, monkeypatch):
    import subprocess

    for field in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{field}_NAME", "Fixture")
        monkeypatch.setenv(f"GIT_{field}_EMAIL", "fixture@example.org")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    root = tmp_path / "project"
    root.mkdir()
    subprocess.check_output(["git", "init", "-b", "main"], cwd=root, text=True)
    src = root / "src"
    src.mkdir()
    (src / "app.py").write_text("print('hello')\n", encoding="utf-8")
    subprocess.check_output(["git", "add", "."], cwd=root, text=True)
    subprocess.check_output(["git", "commit", "-m", "base"], cwd=root, text=True)
    return root


def test_model_provider_writes_diagnostics_on_invalid_patch(tmp_path: Path, git_repo: Path):
    provider = SimpleNamespace(
        generate=AsyncMock(return_value=ModelResponse("not a diff", 12, 34)),
    )
    ledger = SpendingLedger(tmp_path / "ledger.json")
    gateway = ModelGateway(
        provider,
        ledger,
        ModelPricing(1, 1),
        model="mock",
        limit=1,
    )
    diagnostics = tmp_path / "diagnostics.json"
    model_provider = ModelPatchProvider(
        gateway,
        approve=lambda _question: True,
        preflight=development_pricing_preflight(gateway),
        diagnostics_path=diagnostics,
    )
    context = build_bounded_implementation_context(
        git_repo,
        instruction="Task",
        source_files=["src/app.py"],
        max_total_bytes=10_000,
    )
    with pytest.raises(DevelopmentError, match="invalid_patch"):
        asyncio.run(
            model_provider.generate_patch(
                context,
                repo_root=git_repo,
                allowed_paths=["src/"],
                max_loc_delta=50,
            )
        )
    assert diagnostics.is_file()
    payload = json.loads(diagnostics.read_text(encoding="utf-8"))
    assert payload["patch_validation_failure"] == "invalid_patch"
    assert payload["raw_model_response_redacted"] == "not a diff"
    usage = model_provider.patch_usage()
    assert usage["patch_validation_failure"] == "invalid_patch"
    assert usage["patch_diagnostics_path"] == str(diagnostics)