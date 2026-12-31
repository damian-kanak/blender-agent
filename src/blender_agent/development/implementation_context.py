"""Bounded implementation context for Experiment 20A stage A1."""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from blender_agent.development.fingerprints import fingerprint_worktree_file
from blender_agent.development.patch import _assert_safe_worktree_path, _normalize_repo_path
from blender_agent.development.specifications import DevelopmentError

_PRIVATE_KEY_MARK = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
_CREDENTIAL_BASENAMES = frozenset({
    ".env",
    "credentials",
    "secrets",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
})
_CREDENTIAL_SUFFIXES = (".pem", ".p12", ".pfx", ".key")


@dataclass(frozen=True)
class ContextSourceFile:
    path: str
    content: str
    fingerprint: str


@dataclass(frozen=True)
class BoundedImplementationContext:
    instruction: str
    source_files: tuple[ContextSourceFile, ...]
    byte_total: int


def build_bounded_implementation_context(
    repo_root: Path,
    *,
    instruction: str,
    source_files: list[str],
    max_total_bytes: int,
) -> BoundedImplementationContext:
    """Assemble a bounded context from an instruction and explicit tracked paths."""
    normalized_instruction = _validated_instruction(instruction)
    if type(max_total_bytes) is not int or max_total_bytes <= 0:
        raise DevelopmentError("invalid_max_total_bytes")

    root = repo_root.resolve()
    if not root.is_dir():
        raise DevelopmentError("invalid_repo_root")

    paths = _validated_source_file_list(source_files)
    bundled: list[ContextSourceFile] = []
    byte_total = len(normalized_instruction.encode("utf-8"))
    if byte_total > max_total_bytes:
        raise DevelopmentError("context_size_exceeded")

    for relative in paths:
        if _is_credential_path(relative):
            raise DevelopmentError("credential_path")
        _assert_safe_worktree_path(root, relative)
        if not _is_tracked(root, relative):
            raise DevelopmentError("untracked_source_file")
        target = root / relative
        if target.is_symlink():
            raise DevelopmentError("symlink_path")
        if not target.is_file():
            raise DevelopmentError("invalid_source_file")
        payload = target.read_bytes()
        if b"\x00" in payload:
            raise DevelopmentError("binary_source_file")
        try:
            text = payload.decode("utf-8")
        except UnicodeDecodeError as error:
            raise DevelopmentError("binary_source_file") from error
        if _contains_embedded_private_key(text):
            raise DevelopmentError("credential_content")
        file_bytes = len(text.encode("utf-8"))
        byte_total += file_bytes
        if byte_total > max_total_bytes:
            raise DevelopmentError("context_size_exceeded")
        fingerprint = fingerprint_worktree_file(root, relative)
        bundled.append(ContextSourceFile(path=relative, content=text, fingerprint=fingerprint))

    return BoundedImplementationContext(
        instruction=normalized_instruction,
        source_files=tuple(bundled),
        byte_total=byte_total,
    )


def _validated_instruction(instruction: str) -> str:
    if not isinstance(instruction, str):
        raise DevelopmentError("invalid_instruction")
    normalized = instruction.strip()
    if not normalized:
        raise DevelopmentError("invalid_instruction")
    return normalized


def _validated_source_file_list(source_files: list[str]) -> list[str]:
    if not isinstance(source_files, list) or not source_files:
        raise DevelopmentError("invalid_source_files")
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in source_files:
        if not isinstance(raw, str) or not raw.strip() or raw != raw.strip():
            raise DevelopmentError("invalid_source_files")
        path = _normalize_repo_path(raw)
        if path in seen:
            raise DevelopmentError("invalid_source_files")
        seen.add(path)
        normalized.append(path)
    return normalized


def _is_tracked(repo_root: Path, relative: str) -> bool:
    completed = subprocess.run(
        ["git", "ls-files", "--error-unmatch", "--", relative.replace("\\", "/")],
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    return completed.returncode == 0


def _is_credential_path(relative: str) -> bool:
    parts = Path(relative).parts
    if not parts:
        return True
    basename = parts[-1].lower()
    if basename in _CREDENTIAL_BASENAMES:
        return True
    if basename.startswith(".env."):
        return True
    if any(part == ".ssh" for part in parts):
        return True
    return basename.endswith(_CREDENTIAL_SUFFIXES)


def _contains_embedded_private_key(text: str) -> bool:
    return _PRIVATE_KEY_MARK.search(text) is not None