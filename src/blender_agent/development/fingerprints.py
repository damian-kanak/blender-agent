"""Content fingerprints for verified implementer-produced files."""
from __future__ import annotations

import hashlib
from pathlib import Path

from blender_agent.development.specifications import DevelopmentError

DELETED_FINGERPRINT = "deleted"
_SHA256_HEX_LENGTH = 64


def fingerprint_worktree_files(repo_root: Path, files: list[str]) -> dict[str, str]:
    """Return SHA-256 fingerprints for each verified path in the worktree."""
    fingerprints: dict[str, str] = {}
    for path in files:
        fingerprints[path] = fingerprint_worktree_file(repo_root, path)
    return fingerprints


def fingerprint_worktree_file(repo_root: Path, relative: str) -> str:
    target = repo_root / relative
    if target.is_symlink():
        raise DevelopmentError("symlink_path")
    if not target.exists():
        return DELETED_FINGERPRINT
    if not target.is_file():
        raise DevelopmentError("unsafe_commit_path")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    return digest


def validate_file_fingerprints(files: list[str], fingerprints: object) -> dict[str, str]:
    """Require a fingerprint for every verified file and reject malformed values."""
    if not isinstance(fingerprints, dict) or not fingerprints:
        raise DevelopmentError("file_fingerprints_required")
    normalized: dict[str, str] = {}
    for path in files:
        value = fingerprints.get(path)
        if not isinstance(value, str) or not _is_fingerprint(value):
            raise DevelopmentError("file_fingerprints_required")
        normalized[path] = value
    if set(fingerprints) != set(files):
        raise DevelopmentError("file_fingerprints_mismatch")
    return normalized


def fingerprints_match(expected: dict[str, str], actual: dict[str, str]) -> bool:
    return expected == actual


def _is_fingerprint(value: str) -> bool:
    if value == DELETED_FINGERPRINT:
        return True
    if len(value) != _SHA256_HEX_LENGTH:
        return False
    return all(char in "0123456789abcdef" for char in value)
