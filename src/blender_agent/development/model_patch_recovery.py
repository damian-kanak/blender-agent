"""Recover a valid canonical unified diff from a failed model patch using Git --recount."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from blender_agent.blender.orchestration import write_json
from blender_agent.development.fingerprints import fingerprint_worktree_file
from blender_agent.development.model_patch_diagnostics import DEMO_DIAGNOSTICS_FILENAME
from blender_agent.development.patch import (
    PatchInspection,
    _assert_safe_worktree_path,
    _is_acceptance_checklist_path,
    _normalize_repo_path,
    apply_predefined_patch,
    inspect_unified_diff,
    path_is_allowed,
    validate_patch_against_scope,
)
from blender_agent.development.patch_provider import extract_unified_diff
from blender_agent.development.specifications import DevelopmentError

RECOVERED_CANONICAL_PATCH_FILENAME = "recovered_canonical.patch"
PATCH_RECOVERY_REPORT_FILENAME = "patch_recovery.json"
SOURCE_FINGERPRINTS_FILENAME = "source_fingerprints.json"


def _validate_manifest_file_path(
    project_root: Path,
    raw_path: str,
    allowed_paths: list[str],
) -> str:
    """Reject unsafe manifest paths before any project-root read or write."""
    normalized = _normalize_repo_path(raw_path)
    if _is_acceptance_checklist_path(normalized):
        raise DevelopmentError("protected_checklist_path")
    if not path_is_allowed(normalized, allowed_paths):
        raise DevelopmentError("path_outside_scope")
    _assert_safe_worktree_path(project_root.resolve(), normalized)
    return normalized


def _validate_manifest_files(
    project_root: Path,
    files: object,
    allowed_paths: list[str],
) -> list[dict[str, str]]:
    if not isinstance(files, list) or not files:
        raise DevelopmentError("source_fingerprints_required")
    validated: list[dict[str, str]] = []
    for entry in files:
        if not isinstance(entry, dict):
            raise DevelopmentError("source_fingerprints_required")
        path = entry.get("path")
        fingerprint = entry.get("fingerprint")
        if not isinstance(path, str) or not isinstance(fingerprint, str):
            raise DevelopmentError("source_fingerprints_required")
        normalized = _validate_manifest_file_path(project_root, path, allowed_paths)
        validated.append({"path": normalized, "fingerprint": fingerprint})
    return validated


def _run_git(repo_root: Path, *args: str, input_text: str | None = None) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=repo_root,
        input=input_text,
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise DevelopmentError(detail or "git_command_failed")
    return completed.stdout


def resolve_source_bytes_at_fingerprint(
    project_root: Path,
    relative_path: str,
    fingerprint: str,
    *,
    revision: str | None = None,
) -> bytes:
    """Return file bytes matching fingerprint from the worktree or a named revision."""
    relative_path = _normalize_repo_path(relative_path)
    if fingerprint_worktree_file(project_root, relative_path) == fingerprint:
        return (project_root / relative_path).read_bytes()
    if revision:
        try:
            payload = subprocess.check_output(
                ["git", "show", f"{revision}:{relative_path}"],
                cwd=project_root,
            )
        except subprocess.CalledProcessError as error:
            raise DevelopmentError("source_fingerprint_mismatch") from error
        digest = hashlib.sha256(payload).hexdigest()
        if digest == fingerprint:
            return payload
    raise DevelopmentError("source_fingerprint_mismatch")


def create_fingerprint_matched_disposable_repository(
    project_root: Path,
    *,
    files: list[dict[str, str]],
    revision: str | None = None,
    branch: str | None = None,
) -> Path:
    """Create a temporary Git repository whose tree matches the given source fingerprints."""
    if not files:
        raise DevelopmentError("source_fingerprints_required")
    temp_dir = Path(tempfile.mkdtemp(prefix="model-patch-recovery-"))
    repo_root = temp_dir / "repo"
    repo_root.mkdir(parents=True)
    _run_git(repo_root, "init", "-q")
    _run_git(repo_root, "config", "user.email", "patch-recovery@local")
    _run_git(repo_root, "config", "user.name", "patch-recovery")
    for entry in files:
        path = entry.get("path")
        fingerprint = entry.get("fingerprint")
        if not isinstance(path, str) or not isinstance(fingerprint, str):
            raise DevelopmentError("source_fingerprints_required")
        target = repo_root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(
            resolve_source_bytes_at_fingerprint(
                project_root,
                path,
                fingerprint,
                revision=revision,
            ),
        )
    _run_git(repo_root, "add", "-A")
    _run_git(repo_root, "commit", "-qm", "fingerprint baseline")
    if branch:
        try:
            _run_git(repo_root, "checkout", "-B", branch)
        except DevelopmentError:
            pass
    return repo_root


def git_apply_with_recount(repo_root: Path, patch_text: str) -> None:
    completed = subprocess.run(
        ["git", "apply", "-p1", "--recount", "--whitespace=nowarn"],
        cwd=repo_root,
        input=patch_text,
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        raise DevelopmentError("patch_does_not_apply")


def canonical_diff_after_recount(repo_root: Path, patch_text: str) -> str:
    """Apply raw model patch with --recount, then return ``git diff HEAD``."""
    git_apply_with_recount(repo_root, patch_text)
    diff = _run_git(repo_root, "diff", "HEAD")
    if not diff.strip():
        raise DevelopmentError("empty_patch")
    return diff if diff.endswith("\n") else diff + "\n"


def recover_canonical_patch(
    raw_model_response: str,
    *,
    project_root: Path,
    source_fingerprints: dict[str, Any],
    allowed_paths: list[str],
    max_loc_delta: int,
) -> dict[str, Any]:
    """Recount-apply the raw response on a fingerprint-matched repo and validate the canonical diff."""
    files = _validate_manifest_files(
        project_root,
        source_fingerprints.get("files"),
        allowed_paths,
    )
    revision = source_fingerprints.get("head")
    revision_str = str(revision) if isinstance(revision, str) else None
    branch = source_fingerprints.get("branch")
    branch_str = str(branch) if isinstance(branch, str) else None

    original_failure: str | None = None
    try:
        extract_unified_diff(raw_model_response)
        inspect_unified_diff(raw_model_response, repo_root=project_root)
    except DevelopmentError as error:
        original_failure = str(error)

    repo_root = create_fingerprint_matched_disposable_repository(
        project_root,
        files=files,
        revision=revision_str,
        branch=branch_str,
    )
    try:
        patch_text = extract_unified_diff(raw_model_response)
        canonical_patch = canonical_diff_after_recount(repo_root, patch_text)
        inspection = inspect_unified_diff(canonical_patch, repo_root=repo_root)
        validate_patch_against_scope(
            inspection,
            allowed_paths=allowed_paths,
            max_loc_delta=max_loc_delta,
            repo_root=repo_root,
        )
        verify_root = create_fingerprint_matched_disposable_repository(
            project_root,
            files=files,
            revision=revision_str,
            branch=branch_str,
        )
        try:
            apply_predefined_patch(
                verify_root,
                canonical_patch,
                allowed_paths=allowed_paths,
                max_loc_delta=max_loc_delta,
            )
        finally:
            shutil.rmtree(verify_root.parent, ignore_errors=True)
        applicable = True
        validation_failure: str | None = None
    except DevelopmentError as error:
        applicable = False
        canonical_patch = ""
        inspection = None
        validation_failure = str(error)
    finally:
        shutil.rmtree(repo_root.parent, ignore_errors=True)

    return {
        "patch_applicable": applicable,
        "original_patch_validation_failure": original_failure,
        "recovered_validation_failure": validation_failure,
        "recovered_canonical_patch": canonical_patch if applicable else None,
        "recovered_inspection": _inspection_payload(inspection),
        "source_head": revision_str,
        "source_branch": branch_str,
        "recovery_method": "git_apply_recount_then_diff_head",
    }


def _inspection_payload(inspection: PatchInspection | None) -> dict[str, Any] | None:
    if inspection is None:
        return None
    return {
        "files": list(inspection.files),
        "loc_delta": inspection.loc_delta,
        "insertions": inspection.insertions,
        "deletions": inspection.deletions,
    }


def load_source_fingerprints(
    review_dir: Path,
    *,
    project_root: Path,
    allowed_paths: list[str],
) -> dict[str, Any]:
    path = review_dir / SOURCE_FINGERPRINTS_FILENAME
    if not path.is_file():
        raise DevelopmentError("source_fingerprints_missing")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        _validate_manifest_files(project_root, payload.get("files"), allowed_paths)
    return payload


def write_patch_recovery_artifacts(
    review_dir: Path,
    *,
    recovery_report: dict[str, Any],
    preserve_existing_diagnostics: bool = True,
) -> dict[str, Path]:
    """Write ``recovered_canonical.patch`` and ``patch_recovery.json``; diagnostics are left intact."""
    review_dir.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}
    if preserve_existing_diagnostics:
        diagnostics = review_dir / DEMO_DIAGNOSTICS_FILENAME
        if not diagnostics.is_file():
            raise DevelopmentError("model_patch_diagnostics_missing")
        paths["model_patch_diagnostics"] = diagnostics
    report_path = review_dir / PATCH_RECOVERY_REPORT_FILENAME
    write_json(report_path, recovery_report)
    paths["patch_recovery"] = report_path
    canonical = recovery_report.get("recovered_canonical_patch")
    if isinstance(canonical, str) and canonical:
        patch_path = review_dir / RECOVERED_CANONICAL_PATCH_FILENAME
        patch_path.write_text(canonical, encoding="utf-8")
        paths["recovered_canonical_patch"] = patch_path
    return paths


def recover_from_review_directory(
    review_dir: Path,
    *,
    project_root: Path,
    allowed_paths: list[str],
    max_loc_delta: int,
    write_artifacts: bool = True,
) -> dict[str, Any]:
    diagnostics_path = review_dir / DEMO_DIAGNOSTICS_FILENAME
    if not diagnostics_path.is_file():
        raise DevelopmentError("model_patch_diagnostics_missing")
    diagnostics = json.loads(diagnostics_path.read_text(encoding="utf-8"))
    raw = diagnostics.get("raw_model_response_redacted")
    if not isinstance(raw, str):
        raise DevelopmentError("model_patch_diagnostics_missing")
    source_fingerprints = load_source_fingerprints(
        review_dir,
        project_root=project_root,
        allowed_paths=allowed_paths,
    )
    recovery = recover_canonical_patch(
        raw,
        project_root=project_root,
        source_fingerprints=source_fingerprints,
        allowed_paths=allowed_paths,
        max_loc_delta=max_loc_delta,
    )
    report = {
        **recovery,
        "diagnostics_preserved": True,
        "raw_model_response_bytes": diagnostics.get("raw_model_response_bytes"),
        "failed_patch_validation_failure": diagnostics.get("patch_validation_failure"),
    }
    if write_artifacts:
        artifact_paths = write_patch_recovery_artifacts(review_dir, recovery_report=report)
        report["artifact_paths"] = {key: str(path) for key, path in artifact_paths.items()}
    return report