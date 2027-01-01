"""Coordinated wheel assembly in Blender with deterministic providers."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Sequence

from blender_agent.agents.supervised import quote_paid_request_from_snapshot
from blender_agent.blender.observation import capture_target
from blender_agent.development.implementation_context import (
    BoundedImplementationContext,
    build_bounded_implementation_context,
)
from blender_agent.development.patch_provider import (
    ModelPatchProvider,
    build_patch_prompt,
)
from blender_agent.development.specifications import DevelopmentError
from blender_agent.blender.orchestration import write_json
from blender_agent.coordination.models import CoordinationRunReport, CoordinatedTaskOutcome
from blender_agent.coordination.wheel_agents import WheelSimulationState, build_wheel_simulation_agents
from blender_agent.coordination.coordinator import run_coordinated_tasks
from blender_agent.planning.providers import MOTORCYCLE_FRONT_WHEEL, SimulatedPlanningProvider
from blender_agent.planning.specifications import validate_planned_specifications
from blender_agent.planning.task_graph import PlanningError, TaskSpec


class LiveWheelExecutionError(ValueError):
    pass


MESH_CAPTURE_KEYS = ("tyre", "rim", "hub", "brake_disc_left", "brake_disc_right")


# Wheel runs do not support coordinator checkpoint resume until Blender scene
# state can be rehydrated safely alongside coordination_report.json.
WHEEL_RESTART_RECOVERY_ENABLED = False


def enforce_wheel_execution_policy(
    *,
    paid: bool,
    checkpoint_dir: Path | None,
    resume: bool,
    session: Any,
    tasks: Sequence[TaskSpec],
):
    if paid:
        raise LiveWheelExecutionError("paid_modelling_disabled")
    if not WHEEL_RESTART_RECOVERY_ENABLED and (checkpoint_dir is not None or resume):
        raise LiveWheelExecutionError("wheel_restart_recovery_disabled")
    if session is None:
        return
    for task in tasks:
        if task.retry_safe:
            raise LiveWheelExecutionError("live_coordinator_retries_disabled")


def prepare_wheel_tasks(
    tasks: Sequence[TaskSpec],
    *,
    validate: bool = True,
) -> list[TaskSpec]:
    plan = list(tasks)
    if validate:
        validate_planned_specifications(plan)
    return [replace(task, retry_safe=False) for task in plan]


async def resolve_deterministic_wheel_plan(
    instruction: str = MOTORCYCLE_FRONT_WHEEL,
    *,
    planning_provider: SimulatedPlanningProvider | None = None,
) -> list[TaskSpec]:
    provider = planning_provider or SimulatedPlanningProvider()
    tasks = await provider.decompose(instruction)
    return prepare_wheel_tasks(tasks)


def assembly_capture_targets(state: WheelSimulationState) -> list[str]:
    """Targets for assembly_fit evidence (tyre and rim), not the full five-mesh stack."""
    targets: list[str] = []
    for key in ("tyre", "rim"):
        part = state.parts.get(key)
        if part is not None and getattr(part, "target", None):
            targets.append(part.target)
    return targets


def mesh_capture_targets(state: WheelSimulationState) -> list[tuple[str, str]]:
    targets: list[tuple[str, str]] = []
    for key in MESH_CAPTURE_KEYS:
        part = state.parts.get(key)
        if part is not None and getattr(part, "target", None):
            targets.append((key, part.target))
    return targets


def expected_full_assembly_mesh_targets(state: WheelSimulationState) -> list[str]:
    """Ordered Blender object names for the five-mesh full-assembly preview."""
    return [target for _label, target in mesh_capture_targets(state)]


WHEEL_FEATURE_PATCH_REVIEW_DIRNAME = "feature_patch_review"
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
    patch_text: str | None = None,
    usage: dict[str, Any] | None = None,
) -> dict[str, Path]:
    """Persist fingerprints (and optional diff) for human review before apply."""
    review_dir.mkdir(parents=True, exist_ok=True)
    fingerprints_path = review_dir / "source_fingerprints.json"
    write_json(fingerprints_path, {"files": context_source_fingerprints(context)})
    paths: dict[str, Path] = {"source_fingerprints": fingerprints_path}
    if patch_text is not None:
        patch_path = review_dir / "generated.patch"
        patch_path.write_text(patch_text, encoding="utf-8")
        paths["generated_patch"] = patch_path
    preparation_path = review_dir / "preparation.json"
    write_json(
        preparation_path,
        {
            "feature": "wheel_full_assembly_capture",
            "instruction": context.instruction,
            "allowed_paths": list(WHEEL_FEATURE_PATCH_ALLOWED_PATHS),
            "estimate": estimate,
            "usage": usage,
        },
    )
    paths["preparation"] = preparation_path
    return paths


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
    estimate = bounded_wheel_feature_patch_estimate(
        repo_root,
        project_root=project_root,
        live=live,
        config_loader=config_loader,
    )
    if estimate_only:
        paths = write_wheel_feature_patch_review(review_dir, context=context, estimate=estimate)
        return {
            "status": "estimate_only",
            "billing_mode": estimate["billing_mode"],
            "actual_spending": False,
            "estimate": estimate,
            "review_paths": {key: str(path) for key, path in paths.items()},
        }
    if provider is None:
        provider = create_wheel_feature_patch_provider(
            project_root,
            approve,
            live=live,
            config_loader=config_loader,
        )
    patch_text, inspection = await provider.generate_patch(
        context,
        repo_root=repo_root,
        allowed_paths=list(WHEEL_FEATURE_PATCH_ALLOWED_PATHS),
        max_loc_delta=WHEEL_FEATURE_PATCH_MAX_LOC_DELTA,
    )
    usage = provider.patch_usage()
    paths = write_wheel_feature_patch_review(
        review_dir,
        context=context,
        estimate=estimate,
        patch_text=patch_text,
        usage=usage,
    )
    return {
        "status": "patch_prepared",
        "billing_mode": estimate["billing_mode"],
        "actual_spending": bool(usage.get("gateway_called")),
        "estimate": estimate,
        "usage": usage,
        "patch_paths": list(inspection.files),
        "review_paths": {key: str(path) for key, path in paths.items()},
    }


async def capture_wheel_blender_evidence(
    session,
    state: WheelSimulationState,
    run_dir: Path,
) -> dict[str, Any]:
    """Capture each mesh and a multi-target assembly sheet using targeted look."""
    run_dir.mkdir(parents=True, exist_ok=True)
    captures: dict[str, Any] = {"meshes": {}, "assembly": None}

    def record_folder(label: str, *, targets: list[str], bucket: dict[str, Any] | None = None):
        folder = run_dir / "captures" / label
        preview = folder / "angles_0.png"
        if not preview.is_file():
            return False
        entry = {
            "target": targets[0] if len(targets) == 1 else None,
            "targets": targets,
            "previews": [preview.relative_to(run_dir).as_posix()],
            "caption": (folder / "caption.txt").read_text(encoding="utf-8")
            if (folder / "caption.txt").is_file()
            else None,
        }
        if bucket is None:
            captures["meshes"][label] = {
                "target": entry["target"],
                "previews": entry["previews"],
                "caption": entry["caption"],
            }
        else:
            bucket.update({
                "targets": targets,
                "previews": entry["previews"],
                "caption": entry["caption"],
            })
        return True

    for label, target in mesh_capture_targets(state):
        folder = run_dir / "captures" / label
        folder.mkdir(parents=True, exist_ok=True)
        if not record_folder(label, targets=[target]):
            paths = await capture_target(session, [target], folder)
            captures["meshes"][label] = {
                "target": target,
                "previews": [path.relative_to(run_dir).as_posix() for path in paths],
                "caption": (folder / "caption.txt").read_text(encoding="utf-8")
                if (folder / "caption.txt").is_file()
                else None,
            }

    assembly_targets = assembly_capture_targets(state)
    assembly_bucket: dict[str, Any] = {}
    if len(assembly_targets) >= 2:
        folder = run_dir / "captures" / "assembly"
        folder.mkdir(parents=True, exist_ok=True)
        if record_folder("assembly", targets=assembly_targets, bucket=assembly_bucket):
            captures["assembly"] = assembly_bucket
        else:
            paths = await capture_target(session, assembly_targets, folder)
            captures["assembly"] = {
                "targets": assembly_targets,
                "previews": [path.relative_to(run_dir).as_posix() for path in paths],
                "caption": (folder / "caption.txt").read_text(encoding="utf-8")
                if (folder / "caption.txt").is_file()
                else None,
            }
    return captures


def _serialize_outcome(outcome: CoordinatedTaskOutcome) -> dict[str, Any]:
    row: dict[str, Any] = {
        "task_id": outcome.task_id,
        "status": outcome.status,
        "reason": outcome.reason,
        "blocked_by": list(outcome.blocked_by),
        "escalation_required": outcome.escalation_required,
        "attempts": len(outcome.attempts),
    }
    if outcome.result is not None:
        row["agent_id"] = outcome.result.agent_id
        row["outputs"] = dict(outcome.result.outputs)
    return row


def build_coordination_execution_report(
    report: CoordinationRunReport,
    state: WheelSimulationState,
    *,
    scene_mode: str,
    planning_source: str,
    captures: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "experiment": "19b-coordinated-wheel",
        "run_id": report.run_id,
        "status": report.status,
        "scene_mode": scene_mode,
        "planning_source": planning_source,
        "scene_id": state.scene_id,
        "execution_order": list(report.execution_order),
        "coordination": {
            "status": report.status,
            "outcomes": {
                task_id: _serialize_outcome(outcome)
                for task_id, outcome in report.outcomes.items()
            },
        },
        "components": dict(state.component_reports),
        "assembly": {
            "passed": (
                report.outcomes["assembly_fit"].result.outputs.get("assembly_passed")
                if report.outcomes.get("assembly_fit") and report.outcomes["assembly_fit"].result
                else None
            ),
        },
        "captures": captures,
        "modelling_paid_responses": 0,
        "modelling_settled_cost_usd": "0.00",
        "paid_responses": 0,
        "settled_cost_usd": "0.00",
    }


def write_coordination_execution_report(run_dir: Path, document: dict[str, Any]):
    write_json(run_dir / "coordination_report.json", document)


async def run_coordinated_wheel_assembly(
    run_dir: Path,
    *,
    run_id: str,
    session=None,
    scene_id: int | None = None,
    instruction: str = MOTORCYCLE_FRONT_WHEEL,
    tasks: Sequence[TaskSpec] | None = None,
    planning_provider: SimulatedPlanningProvider | None = None,
    paid: bool = False,
    approve: Callable[[str], bool] = lambda _question: False,
    checkpoint_dir: Path | None = None,
    resume: bool = False,
) -> tuple[CoordinationRunReport, WheelSimulationState, dict[str, Any]]:
    run_dir.mkdir(parents=True, exist_ok=True)
    if tasks is None:
        provider = planning_provider or SimulatedPlanningProvider()
        raw_tasks = await provider.decompose(instruction)
        planning_source = "simulated_provider"
    else:
        raw_tasks = list(tasks)
        planning_source = "explicit_tasks"

    enforce_wheel_execution_policy(
        paid=paid,
        checkpoint_dir=checkpoint_dir,
        resume=resume,
        session=session,
        tasks=raw_tasks,
    )
    validate_planned_specifications(raw_tasks)
    plan_tasks = prepare_wheel_tasks(raw_tasks, validate=False)
    if session is not None and type(scene_id) is not int:
        raise ValueError("An isolated Blender scene ID is required")

    state = WheelSimulationState(
        run_dir=run_dir,
        session=session,
        scene_id=scene_id,
        paid=paid,
        approve=approve,
    )
    coordination_report = await run_coordinated_tasks(
        run_id=run_id,
        tasks=plan_tasks,
        agents=build_wheel_simulation_agents(state),
        checkpoint_dir=None,
        resume=False,
    )
    scene_mode = "blender" if session is not None else "simulation"
    captures = None
    if session is not None and coordination_report.status == "success":
        captures = await capture_wheel_blender_evidence(session, state, run_dir)
    document = build_coordination_execution_report(
        coordination_report,
        state,
        scene_mode=scene_mode,
        planning_source=planning_source,
        captures=captures,
    )
    if session is not None:
        document["preview_source"] = "blender_targeted_capture"
    write_coordination_execution_report(run_dir, document)
    return coordination_report, state, document