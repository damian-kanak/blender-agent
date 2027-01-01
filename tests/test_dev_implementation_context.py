"""Bounded implementation context builder (Experiment 20A stage A1)."""
import hashlib
import os
import subprocess
from pathlib import Path

import pytest

from blender_agent.development.implementation_context import build_bounded_implementation_context
from blender_agent.development.specifications import DevelopmentError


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
    git(root, "init", "-b", "experiment-20a-intelligent-implementer")
    src = root / "src"
    src.mkdir()
    (src / "app.py").write_text("print('hello')\n", encoding="utf-8")
    (root / "README.md").write_text("readme\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-m", "base")
    return root


def test_builds_context_from_explicit_tracked_files(git_repo: Path):
    context = build_bounded_implementation_context(
        git_repo,
        instruction="Add a helper next to app.py",
        source_files=["src/app.py", "README.md"],
        max_total_bytes=10_000,
    )
    assert context.instruction == "Add a helper next to app.py"
    assert context.byte_total > 0
    paths = [entry.path for entry in context.source_files]
    assert paths == ["src/app.py", "README.md"]
    app = context.source_files[0]
    assert app.content == "print('hello')\n"
    assert app.fingerprint == hashlib.sha256(app.content.encode("utf-8")).hexdigest()


def test_rejects_untracked_source_file(git_repo: Path):
    (git_repo / "src" / "draft.py").write_text("# draft\n", encoding="utf-8")
    with pytest.raises(DevelopmentError, match="untracked_source_file"):
        build_bounded_implementation_context(
            git_repo,
            instruction="Use draft",
            source_files=["src/draft.py"],
            max_total_bytes=1_000,
        )


def test_rejects_context_size_exceeded(git_repo: Path):
    with pytest.raises(DevelopmentError, match="context_size_exceeded"):
        build_bounded_implementation_context(
            git_repo,
            instruction="tiny",
            source_files=["src/app.py"],
            max_total_bytes=10,
        )


def test_rejects_symlink_source_file(git_repo: Path, tmp_path: Path):
    outside = tmp_path / "outside.py"
    outside.write_text("leak\n", encoding="utf-8")
    target = git_repo / "src" / "app.py"
    target.unlink()
    target.symlink_to(outside)
    git(git_repo, "add", "src/app.py")
    git(git_repo, "commit", "-m", "symlink")
    with pytest.raises(DevelopmentError, match="symlink_path"):
        build_bounded_implementation_context(
            git_repo,
            instruction="patch app",
            source_files=["src/app.py"],
            max_total_bytes=1_000,
        )


def test_rejects_path_outside_repository(git_repo: Path):
    with pytest.raises(DevelopmentError, match="unsafe_patch_path"):
        build_bounded_implementation_context(
            git_repo,
            instruction="escape",
            source_files=["../escape.py"],
            max_total_bytes=1_000,
        )


def test_rejects_credential_path(git_repo: Path):
    (git_repo / ".env").write_text("OPENAI_API_KEY=secret\n", encoding="utf-8")
    git(git_repo, "add", ".env")
    git(git_repo, "commit", "-m", "env")
    with pytest.raises(DevelopmentError, match="credential_path"):
        build_bounded_implementation_context(
            git_repo,
            instruction="read env",
            source_files=[".env"],
            max_total_bytes=1_000,
        )


def test_rejects_embedded_private_key(git_repo: Path):
    (git_repo / "src" / "material.txt").write_text(
        "-----BEGIN RSA PRIVATE KEY-----\nMIIB\n-----END RSA PRIVATE KEY-----\n",
        encoding="utf-8",
    )
    git(git_repo, "add", "src/material.txt")
    git(git_repo, "commit", "-m", "key")
    with pytest.raises(DevelopmentError, match="credential_content"):
        build_bounded_implementation_context(
            git_repo,
            instruction="read key",
            source_files=["src/material.txt"],
            max_total_bytes=5_000,
        )


def test_rejects_nonliteral_tracked_path_prefix(git_repo: Path):
    with pytest.raises(DevelopmentError, match="nonliteral_tracked_path"):
        build_bounded_implementation_context(
            git_repo,
            instruction="read tree",
            source_files=["src"],
            max_total_bytes=1_000,
        )


def test_rejects_file_larger_than_remaining_budget(git_repo: Path):
    (git_repo / "src" / "big.py").write_text("x" * 500, encoding="utf-8")
    git(git_repo, "add", "src/big.py")
    git(git_repo, "commit", "-m", "big")
    with pytest.raises(DevelopmentError, match="context_size_exceeded"):
        build_bounded_implementation_context(
            git_repo,
            instruction="x" * 50,
            source_files=["src/big.py"],
            max_total_bytes=100,
        )


def test_rejects_github_token_in_source_content(git_repo: Path):
    token = "ghp_" + ("a" * 36)
    (git_repo / "src" / "token.txt").write_text(f"# api\n{token}\n", encoding="utf-8")
    git(git_repo, "add", "src/token.txt")
    git(git_repo, "commit", "-m", "token")
    with pytest.raises(DevelopmentError, match="credential_content"):
        build_bounded_implementation_context(
            git_repo,
            instruction="scan",
            source_files=["src/token.txt"],
            max_total_bytes=1_000,
        )


def test_rejects_empty_instruction(git_repo: Path):
    with pytest.raises(DevelopmentError, match="invalid_instruction"):
        build_bounded_implementation_context(
            git_repo,
            instruction="   ",
            source_files=["src/app.py"],
            max_total_bytes=1_000,
        )