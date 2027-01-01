"""Validate development TaskSpec schemas before coordinated execution."""
from __future__ import annotations

from blender_agent.planning.task_graph import TaskSpec

KIND_COMPONENTS = {
    "setup": frozenset({"branch"}),
    "plan": frozenset({"scope"}),
    "implement": frozenset({"code"}),
    "commit": frozenset({"git"}),
    "verify": frozenset({"tests", "acceptance"}),
    "orchestrate": frozenset({"finish"}),
    "handoff": frozenset({"pr"}),
}

SPEC_SCHEMAS = {
    "branch": frozenset({"branch_name", "checklist_path"}),
    "scope": frozenset({"plan_id", "max_tasks"}),
    "code": frozenset({
        "allowed_paths",
        "max_loc_delta",
        "source_files",
        "max_context_bytes",
        "validate_print_literal",
    }),
    "git": frozenset({"expected_head", "expected_files", "commit_message", "implementer_task_id"}),
    "tests": frozenset({"orchestrator_command"}),
    "acceptance": frozenset({"checklist_path", "evidence_path"}),
    "finish": frozenset({"orchestrator_command"}),
    "pr": frozenset({"require_open_pr"}),
}

SPEC_REQUIRED_KEYS = {
    "branch": frozenset({"branch_name", "checklist_path"}),
    "scope": frozenset({"plan_id", "max_tasks"}),
    "code": frozenset({"allowed_paths", "max_loc_delta"}),
    "git": frozenset({"expected_head", "expected_files", "commit_message", "implementer_task_id"}),
    "tests": frozenset({"orchestrator_command"}),
    "acceptance": frozenset({"checklist_path", "evidence_path"}),
    "finish": frozenset({"orchestrator_command"}),
    "pr": frozenset({"require_open_pr"}),
}

VERIFICATION_CRITERIA = {
    "branch": frozenset({"branch_matches", "checklist_present"}),
    "scope": frozenset({"plan_fingerprint"}),
    "code": frozenset({"changes_within_scope"}),
    "git": frozenset({"commit_created", "verified_files_only"}),
    "tests": frozenset({"tests_passed", "tests_evidence_current"}),
    "acceptance": frozenset({"acceptance_recorded"}),
    "finish": frozenset({"finish_ready"}),
    "pr": frozenset({"handoff_complete"}),
}


class DevelopmentError(ValueError):
    pass


def _require_keys(task: TaskSpec, allowed: frozenset[str]):
    spec = task.specification
    if not isinstance(spec, dict):
        raise DevelopmentError(f"unsupported_specification:{task.task_id}")
    keys = frozenset(spec)
    if not keys <= allowed:
        raise DevelopmentError(f"unsupported_specification:{task.task_id}")
    required = SPEC_REQUIRED_KEYS.get(task.component, allowed)
    if not required <= keys:
        raise DevelopmentError(f"unsupported_specification:{task.task_id}")


def _validate_kind_component(task: TaskSpec):
    allowed = KIND_COMPONENTS.get(task.kind)
    if allowed is None or task.component not in allowed:
        raise DevelopmentError(f"unsupported_dev_task:{task.task_id}")


def _positive_int(value, task_id: str):
    if type(value) is not int or value <= 0:
        raise DevelopmentError(f"unsupported_specification:{task_id}")


def validate_development_task(task: TaskSpec):
    """Validate one development task before any repo mutation or orchestrator call."""
    _validate_kind_component(task)
    component = task.component
    if component is None:
        raise DevelopmentError(f"unsupported_dev_task:{task.task_id}")
    _require_keys(task, SPEC_SCHEMAS[component])
    spec = task.specification
    if component == "branch":
        if not isinstance(spec["branch_name"], str) or not spec["branch_name"].strip():
            raise DevelopmentError(f"unsupported_specification:{task.task_id}")
        if not isinstance(spec["checklist_path"], str) or not spec["checklist_path"].endswith(".json"):
            raise DevelopmentError(f"unsupported_specification:{task.task_id}")
    if component == "scope":
        if not isinstance(spec["plan_id"], str) or not spec["plan_id"].strip():
            raise DevelopmentError(f"unsupported_specification:{task.task_id}")
        _positive_int(spec["max_tasks"], task.task_id)
    if component == "code":
        paths = spec["allowed_paths"]
        if not isinstance(paths, list) or not paths or not all(isinstance(p, str) for p in paths):
            raise DevelopmentError(f"unsupported_specification:{task.task_id}")
        _positive_int(spec["max_loc_delta"], task.task_id)
        if "source_files" in spec:
            paths = spec["source_files"]
            if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p.strip() for p in paths):
                raise DevelopmentError(f"unsupported_specification:{task.task_id}")
        if "max_context_bytes" in spec:
            _positive_int(spec["max_context_bytes"], task.task_id)
    if component == "git":
        if not isinstance(spec["expected_head"], str) or not spec["expected_head"].strip():
            raise DevelopmentError(f"unsupported_specification:{task.task_id}")
        files = spec["expected_files"]
        if (
            not isinstance(files, list)
            or not files
            or not all(isinstance(path, str) and path.strip() for path in files)
        ):
            raise DevelopmentError(f"unsupported_specification:{task.task_id}")
        if not isinstance(spec["commit_message"], str) or not spec["commit_message"].strip():
            raise DevelopmentError(f"unsupported_specification:{task.task_id}")
        if not isinstance(spec["implementer_task_id"], str) or not spec["implementer_task_id"].strip():
            raise DevelopmentError(f"unsupported_specification:{task.task_id}")
    if component == "tests":
        if spec["orchestrator_command"] != "test":
            raise DevelopmentError(f"unsupported_orchestrator_command:{task.task_id}")
    if component == "finish":
        if spec["orchestrator_command"] != "finish":
            raise DevelopmentError(f"unsupported_orchestrator_command:{task.task_id}")
    if component == "acceptance":
        for key in ("checklist_path", "evidence_path"):
            if not isinstance(spec[key], str) or not spec[key]:
                raise DevelopmentError(f"unsupported_specification:{task.task_id}")
    if component == "pr" and type(spec["require_open_pr"]) is not bool:
        raise DevelopmentError(f"unsupported_specification:{task.task_id}")
    expected_criteria = VERIFICATION_CRITERIA[component]
    if frozenset(task.verification_criteria) != expected_criteria:
        raise DevelopmentError(f"unsupported_verification_criteria:{task.task_id}")


def validate_development_specifications(tasks: list[TaskSpec]):
    for task in tasks:
        validate_development_task(task)