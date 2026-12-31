"""Validate and apply predefined unified diffs before any worktree mutation."""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from blender_agent.development.specifications import DevelopmentError

_UNSAFE_MODES = frozenset({"120000", "160000"})
_MAX_PATCH_BYTES = 1_000_000


@dataclass(frozen=True)
class PatchInspection:
    files: tuple[str, ...]
    loc_delta: int
    insertions: int
    deletions: int


def inspect_unified_diff(patch_text: str) -> PatchInspection:
    """Parse a unified diff and reject unsafe content before apply."""
    if not isinstance(patch_text, str) or not patch_text.strip():
        raise DevelopmentError("empty_patch")
    encoded = patch_text.encode("utf-8")
    if len(encoded) > _MAX_PATCH_BYTES:
        raise DevelopmentError("patch_too_large")
    if "\x00" in patch_text:
        raise DevelopmentError("invalid_patch")

    files: list[str] = []
    seen: set[str] = set()
    insertions = 0
    deletions = 0
    saw_header = False

    for raw_line in patch_text.splitlines():
        line = raw_line.rstrip("\r")
        if line.startswith("diff --git "):
            saw_header = True
            left, right = _parse_diff_git_paths(line)
            _record_path(left, files, seen)
            _record_path(right, files, seen)
            continue
        if line.startswith("rename from ") or line.startswith("copy from "):
            _record_path(line.split(" ", 2)[2], files, seen)
            continue
        if line.startswith("rename to ") or line.startswith("copy to "):
            _record_path(line.split(" ", 2)[2], files, seen)
            continue
        if line.startswith("--- ") or line.startswith("+++ "):
            saw_header = True
            path = _header_path(line[4:])
            if path is not None:
                _record_path(path, files, seen)
            continue
        if line.startswith("new file mode ") or line.startswith("deleted file mode "):
            _reject_unsafe_mode(line.rsplit(" ", 1)[-1])
            continue
        if line.startswith("new mode ") or line.startswith("old mode "):
            _reject_unsafe_mode(line.rsplit(" ", 1)[-1])
            continue
        if line.startswith("GIT binary patch") or line.startswith("Binary files "):
            raise DevelopmentError("binary_patch")
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+"):
            insertions += 1
        elif line.startswith("-"):
            deletions += 1

    if not saw_header or not files:
        raise DevelopmentError("invalid_patch")

    loc_delta = insertions + deletions
    if loc_delta <= 0:
        raise DevelopmentError("empty_patch")
    return PatchInspection(
        files=tuple(files),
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
) -> None:
    """Reject path or size violations before the worktree is mutated."""
    _validate_allowed_paths(allowed_paths)
    if type(max_loc_delta) is not int or max_loc_delta <= 0:
        raise DevelopmentError("invalid_max_loc_delta")
    if inspection.loc_delta > max_loc_delta:
        raise DevelopmentError("loc_delta_exceeded")
    root = repo_root.resolve()
    for path in inspection.files:
        if not path_is_allowed(path, allowed_paths):
            raise DevelopmentError("path_outside_scope")
        _assert_safe_worktree_path(root, path)


def apply_predefined_patch(
    repo_root: Path,
    patch_text: str,
    *,
    allowed_paths: list[str],
    max_loc_delta: int,
) -> PatchInspection:
    """Validate a predefined patch, then apply it only if every check passes."""
    inspection = inspect_unified_diff(patch_text)
    validate_patch_against_scope(
        inspection,
        allowed_paths=allowed_paths,
        max_loc_delta=max_loc_delta,
        repo_root=repo_root,
    )
    payload = patch_text if patch_text.endswith("\n") else patch_text + "\n"
    _git_apply(repo_root, payload, check_only=True)
    _git_apply(repo_root, payload, check_only=False)
    return inspection


def path_is_allowed(path: str, allowed_paths: list[str]) -> bool:
    for allowed in allowed_paths:
        prefix = allowed[:-1] if allowed.endswith("/") else allowed
        if path == prefix or path.startswith(prefix + "/"):
            return True
    return False


def _validate_allowed_paths(allowed_paths: list[str]) -> None:
    if not isinstance(allowed_paths, list) or not allowed_paths:
        raise DevelopmentError("invalid_allowed_paths")
    for allowed in allowed_paths:
        if not isinstance(allowed, str) or not allowed.strip() or allowed != allowed.strip():
            raise DevelopmentError("invalid_allowed_paths")
        _normalize_repo_path(allowed[:-1] if allowed.endswith("/") else allowed)


def _parse_diff_git_paths(line: str) -> tuple[str, str]:
    rest = line[len("diff --git "):]
    if '"' in rest:
        raise DevelopmentError("quoted_patch_path")
    if not rest.startswith("a/"):
        raise DevelopmentError("unsupported_patch_header")
    marker = " b/"
    index = rest.find(marker)
    if index < 0:
        raise DevelopmentError("unsupported_patch_header")
    left = rest[2:index]
    right = rest[index + len(marker):]
    if not left or not right:
        raise DevelopmentError("invalid_patch")
    return left, right


def _header_path(raw: str) -> str | None:
    value = raw.split("\t", 1)[0]
    if value == "/dev/null":
        return None
    if value.startswith("a/") or value.startswith("b/"):
        value = value[2:]
    return value


def _record_path(raw: str, files: list[str], seen: set[str]) -> None:
    path = _normalize_repo_path(raw)
    if path not in seen:
        seen.add(path)
        files.append(path)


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


def _reject_unsafe_mode(mode: str) -> None:
    if mode in _UNSAFE_MODES:
        raise DevelopmentError("unsafe_patch_mode")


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
    command = ["git", "apply", "--whitespace=nowarn"]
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
