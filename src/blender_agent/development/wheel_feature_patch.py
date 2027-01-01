"""Experiment 20B: patch preparation for full wheel assembly capture (review only)."""
from __future__ import annotations

import hashlib
import json
import secrets
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from blender_agent.agents.supervised import quote_paid_request_from_snapshot
from blender_agent.blender.orchestration import write_json
from blender_agent.development.implementation_context import (
    BoundedImplementationContext,
    build_bounded_implementation_context,
)
from blender_agent.development.model_patch_diagnostics import DEMO_DIAGNOSTICS_FILENAME
from blender_agent.development.patch_provider import (
    ModelPatchProvider,
    build_patch_prompt,
)
from blender_agent.development.specifications import DevelopmentError

WHEEL_FEATURE_PATCH_REVIEW_DIRNAME = "feature_patch_review"
WHEEL_FEATURE_PATCH_RUNS_DIRNAME = "runs"
GENERATED_PATCH_FILENAME = "generated.patch"
WHEEL_FEATURE_PATCH_ALLOWED_PATHS = ("src/blender_agent/coordination/wheel_blender.py",)
WHEEL_FEATURE_PATCH_MAX_LOC_DELTA = 200
WHEEL_FEATURE_PATCH_MAX_CONTEXT_BYTES = 256_000
WHEEL_FEATURE_PATCH_MAX_MODEL_REQUESTS = 1
WHEEL_FEATURE_PATCH_TASK_INSTRUCTION = (
    "Implement experiment 20B full wheel assembly preview capture in this file only. "
    "After existing per-mesh captures and the tyre-and-rim assembly preview, add a "
    "captures/full_assembly/ targeted look that includes all five wheel meshes "
    "(tyre, rim, hub, brake_disc_left, brake_disc_right) and expose "
    "captures.full_assembly in the coordination report without removing captures.assembly."
)


def wheel_feature_patch_source_files() -> tuple[str, ...]:
    return WHEEL_FEATURE_PATCH_ALLOWED_PATHS


def build_wheel_feature_patch_context(repo_root: Path) -> BoundedImplementationContext:
    return build_bounded_implementation_context(
        repo_root,
        instruction=WHEEL_FEATURE_PATCH_TASK_INSTRUCTION,
        source_files=list(wheel_feature_patch_source_files()),
        max_total_bytes=WHEEL_FEATURE_PATCH_MAX_CONTEXT_BYTES,
    )


def context_source_fingerprints(context: BoundedImplementationContext) -> list[dict[str, str]]:
    return [{"path": entry.path, "fingerprint": entry.fingerprint} for entry in context.source_files]


def read_repo_revision(repo_root: Path) -> dict[str, str]:
    branch = subprocess.check_output(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=repo_root,
        text=True,
    ).strip()
    head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_root,
        text=True,
    ).strip()
    return {"branch": branch, "head": head}


def patch_text_sha256(patch_text: str) -> str:
    return hashlib.sha256(patch_text.encode("utf-8")).hexdigest()


def wheel_feature_patch_review_base(project_root: Path) -> Path:
    return project_root / "output" / WHEEL_FEATURE_PATCH_REVIEW_DIRNAME


def wheel_feature_patch_runs_root(review_base: Path) -> Path:
    return review_base / WHEEL_FEATURE_PATCH_RUNS_DIRNAME


def allocate_wheel_feature_patch_artifact_dir(
    review_base: Path,
    *,
    run_id: str | None = None,
) -> tuple[Path, str]:
    """Create a new run directory; prior runs under review_base/runs/ are left intact."""
    runs_root = wheel_feature_patch_runs_root(review_base)
    runs_root.mkdir(parents=True, exist_ok=True)
    if run_id is None:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        run_id = f"{stamp}-{secrets.token_hex(3)}"
    review_dir = runs_root / run_id
    review_dir.mkdir(parents=True, exist_ok=False)
    return review_dir, run_id


def attach_wheel_feature_artifact_metadata(
    report: dict[str, Any],
    *,
    review_dir: Path,
    artifact_run_id: str | None = None,
    review_base: Path | None = None,
) -> dict[str, Any]:
    report["review_dir"] = str(review_dir.resolve())
    if artifact_run_id is not None:
        report["artifact_run_id"] = artifact_run_id
    if review_base is not None:
        report["review_base"] = str(review_base.resolve())
    return report


def wheel_feature_diagnostics_path(review_dir: Path) -> Path:
    return review_dir / DEMO_DIAGNOSTICS_FILENAME


def reset_wheel_feature_patch_artifacts(review_dir: Path) -> None:
    """Drop prior patch and diagnostics so a failed run cannot look like success."""
    review_dir.mkdir(parents=True, exist_ok=True)
    for name in (GENERATED_PATCH_FILENAME, DEMO_DIAGNOSTICS_FILENAME):
        path = review_dir / name
        if path.is_file():
            path.unlink()


def load_wheel_feature_patch_diagnostics(review_dir: Path) -> dict[str, Any] | None:
    path = wheel_feature_diagnostics_path(review_dir)
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def summarize_wheel_feature_patch_billing(
    usage: dict[str, Any],
    *,
    live: bool,
) -> dict[str, Any]:
    if live:
        from blender_agent.development.live_implement_harness import live_patch_billing_summary

        return live_patch_billing_summary(usage)
    from blender_agent.development.offline_model_harness import simulated_patch_billing_summary

    return simulated_patch_billing_summary(usage)


def bounded_wheel_feature_patch_estimate(
    repo_root: Path,
    *,
    project_root: Path,
    live: bool = False,
    config_loader: Callable[[], dict[str, str]] | None = None,
    max_output_tokens: int | None = None,
) -> dict[str, Any]:
    """Upper-bound cost for one patch-generation request; no API call."""
    from blender_agent.development.live_implement_harness import (
        bounded_live_implement_patch_estimate,
        offline_simulated_patch_estimate,
    )
    from blender_agent.development.patch_provider import _DEFAULT_MAX_OUTPUT_TOKENS

    output_tokens = (
        max_output_tokens if max_output_tokens is not None else _DEFAULT_MAX_OUTPUT_TOKENS
    )
    context = build_wheel_feature_patch_context(repo_root)
    fingerprints = context_source_fingerprints(context)
    revision = read_repo_revision(repo_root)
    if live:
        estimate = bounded_live_implement_patch_estimate(
            repo_root,
            project_root=project_root,
            source_files=wheel_feature_patch_source_files(),
            task_instruction=WHEEL_FEATURE_PATCH_TASK_INSTRUCTION,
            max_context_bytes=WHEEL_FEATURE_PATCH_MAX_CONTEXT_BYTES,
            config_loader=config_loader,
            max_output_tokens=output_tokens,
        )
    else:
        prompt = build_patch_prompt(context)
        baseline = offline_simulated_patch_estimate(max_output_tokens=output_tokens)
        quote = quote_paid_request_from_snapshot(
            prompt,
            {
                "model": baseline["gateway_model"],
                "input_rate": "2",
                "output_rate": "10",
                "available_usd": "1",
            },
            max_output_tokens=output_tokens,
        )
        estimate = {
            **baseline,
            **quote,
            "estimated_maximum_cost_usd": quote["estimated_cost_usd"],
        }
    estimate["feature"] = "wheel_full_assembly_capture"
    estimate["max_model_requests"] = WHEEL_FEATURE_PATCH_MAX_MODEL_REQUESTS
    estimate["source_fingerprints"] = fingerprints
    estimate["branch"] = revision["branch"]
    estimate["head"] = revision["head"]
    return estimate


def create_wheel_feature_patch_provider(
    project_root: Path,
    approve: Callable[[str], bool],
    *,
    live: bool = False,
    config_loader: Callable[[], dict[str, str]] | None = None,
    simulated_ledger_path: Path | None = None,
    simulated_patch_text: str | None = None,
    diagnostics_path: Path | None = None,
) -> ModelPatchProvider:
    """Build a patch provider for estimate-approved generation (live or mocked)."""
    if live:
        from blender_agent.development.live_implement_harness import create_live_model_patch_provider

        provider, _ledger = create_live_model_patch_provider(
            project_root=project_root,
            approve=approve,
            config_loader=config_loader,
            diagnostics_path=diagnostics_path,
        )
        return provider
    if simulated_ledger_path is None or simulated_patch_text is None:
        raise DevelopmentError("simulated_patch_provider_requires_fixture")
    from blender_agent.development.offline_model_harness import create_disposable_model_patch_provider

    provider, _ledger = create_disposable_model_patch_provider(
        simulated_ledger_path,
        patch_text=simulated_patch_text,
        approve=approve,
        diagnostics_path=diagnostics_path,
    )
    return provider


def write_wheel_feature_patch_review(
    review_dir: Path,
    *,
    context: BoundedImplementationContext,
    estimate: dict[str, Any],
    revision: dict[str, str],
    patch_text: str | None = None,
    patch_billing: dict[str, Any] | None = None,
    preparation_status: str = "patch_prepared",
    patch_validation_failure: str | None = None,
    patch_diagnostics: dict[str, Any] | None = None,
    failure_reason: str | None = None,
) -> dict[str, Path]:
    """Persist fingerprints (and optional diff) for human review before apply."""
    review_dir.mkdir(parents=True, exist_ok=True)
    fingerprints_path = review_dir / "source_fingerprints.json"
    write_json(
        fingerprints_path,
        {
            "branch": revision["branch"],
            "head": revision["head"],
            "files": context_source_fingerprints(context),
        },
    )
    paths: dict[str, Path] = {"source_fingerprints": fingerprints_path}
    patch_hash: str | None = None
    if patch_text is not None:
        patch_hash = patch_text_sha256(patch_text)
        patch_path = review_dir / GENERATED_PATCH_FILENAME
        patch_path.write_text(patch_text, encoding="utf-8")
        paths["generated_patch"] = patch_path
    preparation_path = review_dir / "preparation.json"
    preparation: dict[str, Any] = {
        "feature": "wheel_full_assembly_capture",
        "status": preparation_status,
        "branch": revision["branch"],
        "head": revision["head"],
        "instruction": context.instruction,
        "allowed_paths": list(WHEEL_FEATURE_PATCH_ALLOWED_PATHS),
        "source_fingerprints": context_source_fingerprints(context),
        "patch_sha256": patch_hash,
        "generated_patch_present": patch_text is not None,
        "estimate": estimate,
        "patch_billing": patch_billing,
    }
    if patch_validation_failure is not None:
        preparation["patch_validation_failure"] = patch_validation_failure
    if patch_diagnostics is not None:
        preparation["patch_diagnostics"] = patch_diagnostics
    if failure_reason is not None:
        preparation["failure_reason"] = failure_reason
    write_json(preparation_path, preparation)
    paths["preparation"] = preparation_path
    if patch_diagnostics is not None:
        paths["patch_diagnostics"] = wheel_feature_diagnostics_path(review_dir)
    return paths


def _wheel_feature_patch_failure_report(
    *,
    review_dir: Path,
    context: BoundedImplementationContext,
    estimate: dict[str, Any],
    revision: dict[str, str],
    provider: ModelPatchProvider,
    live: bool,
    preparation_status: str,
    failure_reason: str,
    patch_validation_failure: str | None = None,
) -> dict[str, Any]:
    usage = provider.patch_usage()
    patch_billing = summarize_wheel_feature_patch_billing(usage, live=live)
    patch_diagnostics = load_wheel_feature_patch_diagnostics(review_dir)
    if patch_validation_failure is None and usage.get("patch_validation_failure"):
        patch_validation_failure = str(usage["patch_validation_failure"])
    paths = write_wheel_feature_patch_review(
        review_dir,
        context=context,
        estimate=estimate,
        revision=revision,
        patch_billing=patch_billing,
        preparation_status=preparation_status,
        patch_validation_failure=patch_validation_failure,
        patch_diagnostics=patch_diagnostics,
        failure_reason=failure_reason,
    )
    actual_spending = patch_billing.get("actual_spending", False) if live else False
    report: dict[str, Any] = {
        "status": preparation_status,
        "branch": revision["branch"],
        "head": revision["head"],
        "failure_reason": failure_reason,
        "patch_validation_failure": patch_validation_failure,
        "billing_mode": patch_billing.get("billing_mode"),
        "actual_spending": actual_spending,
        "estimate": estimate,
        "patch_billing": patch_billing,
        "patch_diagnostics": patch_diagnostics,
        "review_paths": {key: str(path) for key, path in paths.items()},
    }
    if patch_validation_failure is not None:
        report["patch_sha256"] = None
    return report


async def prepare_wheel_feature_patch(
    review_dir: Path,
    *,
    repo_root: Path,
    project_root: Path,
    approve: Callable[[str], bool],
    live: bool = False,
    estimate_only: bool = False,
    provider: ModelPatchProvider | None = None,
    config_loader: Callable[[], dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Estimate or generate a feature patch for review; never applies or executes it."""
    context = build_wheel_feature_patch_context(repo_root)
    revision = read_repo_revision(repo_root)
    estimate = bounded_wheel_feature_patch_estimate(
        repo_root,
        project_root=project_root,
        live=live,
        config_loader=config_loader,
    )
    if estimate_only:
        paths = write_wheel_feature_patch_review(
            review_dir,
            context=context,
            estimate=estimate,
            revision=revision,
            preparation_status="estimate_only",
        )
        return {
            "status": "estimate_only",
            "branch": revision["branch"],
            "head": revision["head"],
            "billing_mode": estimate["billing_mode"],
            "actual_spending": False,
            "estimate": estimate,
            "review_paths": {key: str(path) for key, path in paths.items()},
        }
    reset_wheel_feature_patch_artifacts(review_dir)
    diagnostics_path = wheel_feature_diagnostics_path(review_dir)
    if provider is None:
        provider = create_wheel_feature_patch_provider(
            project_root,
            approve,
            live=live,
            config_loader=config_loader,
            diagnostics_path=diagnostics_path,
        )
    try:
        patch_text, inspection = await provider.generate_patch(
            context,
            repo_root=repo_root,
            allowed_paths=list(WHEEL_FEATURE_PATCH_ALLOWED_PATHS),
            max_loc_delta=WHEEL_FEATURE_PATCH_MAX_LOC_DELTA,
        )
    except PermissionError:
        return _wheel_feature_patch_failure_report(
            review_dir=review_dir,
            context=context,
            estimate=estimate,
            revision=revision,
            provider=provider,
            live=live,
            preparation_status="patch_declined",
            failure_reason="patch_approval_declined",
        )
    except DevelopmentError as error:
        return _wheel_feature_patch_failure_report(
            review_dir=review_dir,
            context=context,
            estimate=estimate,
            revision=revision,
            provider=provider,
            live=live,
            preparation_status="patch_failed",
            failure_reason=str(error),
            patch_validation_failure=str(error),
        )
    patch_billing = summarize_wheel_feature_patch_billing(provider.patch_usage(), live=live)
    actual_spending = bool(patch_billing.get("actual_spending"))
    patch_hash = patch_text_sha256(patch_text)
    paths = write_wheel_feature_patch_review(
        review_dir,
        context=context,
        estimate=estimate,
        revision=revision,
        patch_text=patch_text,
        patch_billing=patch_billing,
        preparation_status="patch_prepared",
    )
    return {
        "status": "patch_prepared",
        "branch": revision["branch"],
        "head": revision["head"],
        "patch_sha256": patch_hash,
        "billing_mode": patch_billing["billing_mode"],
        "actual_spending": actual_spending,
        "estimate": estimate,
        "patch_billing": patch_billing,
        "patch_paths": list(inspection.files),
        "review_paths": {key: str(path) for key, path in paths.items()},
    }