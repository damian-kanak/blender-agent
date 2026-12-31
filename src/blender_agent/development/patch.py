"""Validate and apply predefined unified diffs before any worktree mutation."""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from blender_agent.development.specifications import DevelopmentError

_UNSAFE_MODES = frozenset({"120000", "160000"})
_MAX_PATCH_BYTES = 1_000_000
_ACCEPTANCE_PREFIX = "docs/acceptance/"
_SUMMARY_RENAME = re.compile(r"^ (rename|copy) (.+) \(\d+%\)$")
_SUMMARY_MODE = re.compile(
    r"^ (?:create|delete) mode (\d+) (.+)$|^ mode change (\d+) => (\d+) (.+)$"
)


@dataclass(frozen=True)
class PatchInspection:
    files: tuple[str, ...]
    loc_delta: int
    insertions: int
    deletions: int


def inspect_unified_diff(patch_text: str, *, repo_root: Path | None = None) -> PatchInspection:
    """Parse a patch with Git and reject unsafe content before apply."""
    payload = _normalized_patch_text(patch_text)
    numstat = _git_apply_output(repo_root, payload, "--numstat", "-z")
    summary = _git_apply_output(repo_root, payload, "--summary")
    files, insertions, deletions = _parse_numstat(numstat)
    for path in _paths_from_summary(summary):
        if path not in files:
            files.append(path)
    _reject_unsafe_summary_modes(summary)
    if not files:
        raise DevelopmentError("empty_patch")
    normalized = tuple(_normalize_repo_path(path) for path in files)
    loc_delta = insertions + deletions
    return PatchInspection(
        files=normalized,
        loc_delta=loc_delta,
        insertions=insertions,
        deletions=deletions,
    )


def validate_patch_against_scope(
    inspection: PatchInspection,
    *,
    allowed_paths: list[str],
    max_loc_delta: int,
    repo_root: Path,
    protected_paths: list[str] | None = None,
) -> None:
    """Reject path or size violations before the worktree is mutated."""
    _validate_allowed_paths(allowed_paths)
    if type(max_loc_delta) is not int or max_loc_delta <= 0:
        raise DevelopmentError("invalid_max_loc_delta")
    if inspection.loc_delta > max_loc_delta:
        raise DevelopmentError("loc_delta_exceeded")
    protected = {_normalize_repo_path(path) for path in (protected_paths or [])}
    root = repo_root.resolve()
    for path in inspection.files:
        if _is_acceptance_checklist_path(path) or path in protected:
            raise DevelopmentError("protected_checklist_path")
        if not path_is_allowed(path, allowed_paths):
            raise DevelopmentError("path_outside_scope")
        _assert_safe_worktree_path(root, path)


def apply_predefined_patch(
    repo_root: Path,
    patch_text: str,
    *,
    allowed_paths: list[str],
    max_loc_delta: int,
    protected_paths: list[str] | None = None,
) -> PatchInspection:
    """Validate a predefined patch with Git, then apply it only if every check passes."""
    inspection = inspect_unified_diff(patch_text, repo_root=repo_root)
    validate_patch_against_scope(
        inspection,
        allowed_paths=allowed_paths,
        max_loc_delta=max_loc_delta,
        repo_root=repo_root,
        protected_paths=protected_paths,
    )
    payload = _normalized_patch_text(patch_text)
    _git_apply(repo_root, payload, check_only=True)
    _git_apply(repo_root, payload, check_only=False)
    return inspection


def path_is_allowed(path: str, allowed_paths: list[str]) -> bool:
    for allowed in allowed_paths:
        prefix = allowed[:-1] if allowed.endswith("/") else allowed
        if path == prefix or path.startswith(prefix + "/"):
            return True
    return False


def checklist_path_for_branch(branch: str) -> str:
    return f"docs/acceptance/{branch}.json"


def _normalized_patch_text(patch_text: str) -> str:
    if not isinstance(patch_text, str) or not patch_text.strip():
        raise DevelopmentError("empty_patch")
    encoded = patch_text.encode("utf-8")
    if len(encoded) > _MAX_PATCH_BYTES:
        raise DevelopmentError("patch_too_large")
    if "\x00" in patch_text:
        raise DevelopmentError("invalid_patch")
    return patch_text if patch_text.endswith("\n") else patch_text + "\n"


def _git_apply_output(repo_root: Path | None, patch_text: str, *flags: str) -> str:
    command = ["git", "apply", "-p1", *flags]
    completed = subprocess.run(
        command,
        cwd=repo_root,
        input=patch_text,
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        raise DevelopmentError("invalid_patch")
    return completed.stdout


def _parse_numstat(output: str) -> tuple[list[str], int, int]:
    files: list[str] = []
    insertions = 0
    deletions = 0
    for record in output.split("\0"):
        if not record:
            continue
        parts = record.split("\t", 2)
        if len(parts) != 3:
            raise DevelopmentError("invalid_patch")
        added, deleted, path = parts
        if added == "-" or deleted == "-":
            raise DevelopmentError("binary_patch")
        try:
            insertions += int(added)
            deletions += int(deleted)
        except ValueError as error:
            raise DevelopmentError("invalid_patch") from error
        files.append(path)
    return files, insertions, deletions


def _paths_from_summary(summary: str) -> list[str]:
    paths: list[str] = []
    for raw_line in summary.splitlines():
        rename = _SUMMARY_RENAME.match(raw_line)
        if rename:
            paths.extend(_expand_rename_or_copy(rename.group(2)))
            continue
        mode = _SUMMARY_MODE.match(raw_line)
        if mode:
            path = mode.group(2) or mode.group(5)
            if path:
                paths.append(path)
    return paths


def _expand_rename_or_copy(spec: str) -> tuple[str, str]:
    if "{" in spec and "}" in spec:
        prefix, rest = spec.split("{", 1)
        inner, suffix = rest.split("}", 1)
        if " => " not in inner:
            raise DevelopmentError("invalid_patch")
        old, new = inner.split(" => ", 1)
        return prefix + old + suffix, prefix + new + suffix
    if " => " not in spec:
        raise DevelopmentError("invalid_patch")
    old, new = spec.split(" => ", 1)
    return old, new


def _reject_unsafe_summary_modes(summary: str) -> None:
    for raw_line in summary.splitlines():
        mode = _SUMMARY_MODE.match(raw_line)
        if not mode:
            continue
        modes = {mode.group(1), mode.group(3), mode.group(4)} - {None}
        if modes & _UNSAFE_MODES:
            raise DevelopmentError("unsafe_patch_mode")


def _validate_allowed_paths(allowed_paths: list[str]) -> None:
    if not isinstance(allowed_paths, list) or not allowed_paths:
        raise DevelopmentError("invalid_allowed_paths")
    for allowed in allowed_paths:
        if not isinstance(allowed, str) or not allowed.strip() or allowed != allowed.strip():
            raise DevelopmentError("invalid_allowed_paths")
        _normalize_repo_path(allowed[:-1] if allowed.endswith("/") else allowed)


def _normalize_repo_path(raw: str) -> str:
    if not isinstance(raw, str) or not raw or raw != raw.strip():
        raise DevelopmentError("unsafe_patch_path")
    if raw.startswith("/") or raw.startswith("\\") or "\\" in raw:
        raise DevelopmentError("unsafe_patch_path")
    if any(ord(char) < 32 for char in raw):
        raise DevelopmentError("unsafe_patch_path")
    parts = Path(raw).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise DevelopmentError("unsafe_patch_path")
    if parts[0] == ".git" or raw == ".git":
        raise DevelopmentError("unsafe_patch_path")
    return "/".join(parts)


def _is_acceptance_checklist_path(path: str) -> bool:
    return path == "docs/acceptance" or path.startswith(_ACCEPTANCE_PREFIX)


def _assert_safe_worktree_path(repo_root: Path, relative: str) -> None:
    current = repo_root
    for part in Path(relative).parts:
        current = current / part
        if current.is_symlink():
            raise DevelopmentError("symlink_path")
        if current.exists():
            resolved = current.resolve()
            try:
                resolved.relative_to(repo_root)
            except ValueError as error:
                raise DevelopmentError("unsafe_patch_path") from error
        else:
            break
    parent = (repo_root / relative).parent
    if parent.exists():
        try:
            parent.resolve().relative_to(repo_root)
        except ValueError as error:
            raise DevelopmentError("unsafe_patch_path") from error


def _git_apply(repo_root: Path, patch_text: str, *, check_only: bool) -> None:
    command = ["git", "apply", "-p1", "--whitespace=nowarn"]
    if check_only:
        command.append("--check")
    completed = subprocess.run(
        command,
        cwd=repo_root,
        input=patch_text,
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        reason = "patch_does_not_apply" if check_only else "patch_apply_failed"
        raise DevelopmentError(reason)
