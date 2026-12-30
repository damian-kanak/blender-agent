"""Exercise the CLI against disposable repositories and a local bare origin."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

CLI = Path(__file__).resolve().parents[1] / "tools/development.py"


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for field in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{field}_NAME", "Fixture")
        monkeypatch.setenv(f"GIT_{field}_EMAIL", "fixture@example.org")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    gh = tmp_path / "gh"
    gh.write_text('#!/bin/sh\nprintf "%s" "${MOCK_PRS:-[]}"\n')
    gh.chmod(0o755)
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "init", "--bare", str(tmp_path / "origin"))
    git(root, "remote", "add", "origin", str(tmp_path / "origin"))
    (root / ".gitignore").write_text("output/\n__pycache__/\n.pytest_cache/\n")
    (root / "test_example.py").write_text("def test_example(): assert True\n")
    git(root, "add", ".")
    git(root, "commit", "-m", "base")
    git(root, "push", "-u", "origin", "main")
    return root


def invoke(repo, *args, code=0):
    proc = subprocess.run([sys.executable, CLI, *args], cwd=repo, capture_output=True, text=True)
    assert proc.returncode == code, (proc.stdout, proc.stderr)
    data = json.loads(proc.stdout)
    assert data["before"] and data["after"]
    return data


def test_status_and_dirty_blockers(repo):
    (repo / "keep").write_text("local work")
    status = invoke(repo, "status")
    assert status["before"] == status["after"]
    for args in (("start", "experiment-15"), ("test",), ("finish",), ("abandon",)):
        report = invoke(repo, *args, code=1)
        assert report["reason"] == "dirty_worktree"
        assert report["before"] == report["after"]
    assert (repo / "keep").read_text() == "local work"
    assert not (repo / "output").exists()


def test_start_updates_main_in_place(repo):
    git(repo, "switch", "-c", "upstream")
    (repo / "new").write_text("from remote")
    git(repo, "add", "new")
    git(repo, "commit", "-m", "update")
    tip = git(repo, "rev-parse", "HEAD")
    git(repo, "push", "origin", "HEAD:main")
    git(repo, "switch", "main")
    report = invoke(repo, "start", "experiment-15-test")
    assert report["before"]["branch"] == "main"
    assert report["after"]["branch"] == "experiment-15-test"
    assert report["after"]["commit"] == git(repo, "rev-parse", "main") == tip
    assert len(report["after"]["worktrees"]) == 1
    assert invoke(repo, "start", "experiment-16", code=1)["reason"] == "start_requires_main"


@pytest.mark.parametrize("source", ["local", "remote"])
def test_competing_implementation(repo, source):
    if source == "remote":
        git(repo, "push", "origin", "HEAD:refs/heads/experiment-15-original")
    else:
        git(repo, "branch", "experiment-15-original")
    result = invoke(repo, "start", "experiment-15-other", code=1)
    assert result["reason"] == "competing_branch:experiment-15-original"
    assert result["after"]["branch"] == "main"


def test_additional_worktree_and_concurrent_run_block_start(repo, tmp_path):
    lock = repo / ".git/development-orchestrator.lock"
    lock.mkdir()
    assert invoke(repo, "start", "experiment-15", code=1)["reason"] == "operation_in_progress"
    lock.rmdir()
    git(repo, "worktree", "add", "--detach", str(tmp_path / "linked"))
    report = invoke(repo, "start", "experiment-15", code=1)
    assert report["reason"] == "multiple_worktrees"
    assert report["before"]["worktrees"] == report["after"]["worktrees"]


def test_local_main_ahead_is_preserved(repo):
    git(repo, "commit", "--allow-empty", "-m", "local")
    report = invoke(repo, "start", "experiment-15", code=1)
    assert report["reason"] == "main_ahead_or_diverged"
    assert report["before"]["commit"] == report["after"]["commit"]


@pytest.mark.parametrize("body,code,result", [
    ("assert True", 0, "passed"), ("assert False", 1, "failed"),
    ("open('unexpected', 'w').close()", 1, "pending"),
])
def test_regression_evidence(repo, body, code, result):
    (repo / "test_example.py").write_text("def test_example(): " + body + "\n")
    git(repo, "commit", "--allow-empty", "-am", "case")
    report = invoke(repo, "test", code=code)
    assert report["after"]["evidence"]["tests"] == {
        "commit": report["before"]["commit"], "result": result, "status": "current",
    }
    if result == "pending":
        assert report["reason"] == "dirty_worktree"


def feature(repo, monkeypatch):
    git(repo, "switch", "-c", "experiment-15")
    git(repo, "commit", "--allow-empty", "-m", "new work")
    git(repo, "push", "-u", "origin", "HEAD")
    head = git(repo, "rev-parse", "HEAD")
    row = {"number": 3, "state": "OPEN", "headRefOid": head, "baseRefName": "main",
           "reviewDecision": "", "isDraft": False, "url": "example", "isCrossRepository": False}
    monkeypatch.setenv("MOCK_PRS", json.dumps([row]))
    return head


def test_finish_requires_matching_evidence_and_never_merges(repo, monkeypatch):
    base = git(repo, "rev-parse", "main")
    head = feature(repo, monkeypatch)
    assert invoke(repo, "finish", code=1)["reason"] == "tests_missing"
    directory = repo / "output/evidence"
    directory.mkdir(parents=True)
    (directory / "tests.json").write_text(json.dumps({"commit": head, "result": "passed"}))
    path = directory / "acceptance.json"
    path.write_text(json.dumps({"commit": base, "result": "passed"}))
    assert invoke(repo, "finish", code=1)["reason"] == "acceptance_stale"
    record = {"commit": head, "result": "passed", "criteria": {"manual check": False}}
    path.write_text(json.dumps(record))
    assert invoke(repo, "finish", code=1)["reason"] == "acceptance_criteria_incomplete"
    record["criteria"]["manual check"] = True
    path.write_text(json.dumps(record))
    report = invoke(repo, "finish")
    assert report["status"] == "awaiting_approval"
    assert report["details"]["approval_required"] == "merge"
    assert git(repo, "rev-parse", "main") == base
    monkeypatch.setenv("MOCK_PRS", os.environ["MOCK_PRS"].replace(head, base))
    assert invoke(repo, "finish", code=1)["reason"] == "matching_open_pr_required"


def test_abandon_is_only_a_plan(repo, monkeypatch):
    assert invoke(repo, "abandon", code=1)["reason"] == "protected_branch"
    head = feature(repo, monkeypatch)
    before = git(repo, "show-ref")
    report = invoke(repo, "abandon")
    assert report["status"] == "awaiting_approval"
    assert report["details"]["preserve"] == head
    assert report["details"]["approval_required"] == "close_or_discard"
    assert git(repo, "show-ref") == before
    assert git(repo, "branch", "--show-current") == "experiment-15"


def test_in_progress_git_operation(repo):
    marker = repo / ".git/MERGE_HEAD"
    marker.write_text(git(repo, "rev-parse", "HEAD") + "\n")
    report = invoke(repo, "start", "experiment-15", code=1)
    assert report["reason"] == "git_operation_in_progress:MERGE_HEAD"
    assert marker.exists()


def test_evidence_symlink_does_not_overwrite_files(repo, tmp_path):
    outside = tmp_path / "other"
    outside.mkdir()
    (repo / "output").mkdir()
    (repo / "output/evidence").symlink_to(outside, target_is_directory=True)
    report = invoke(repo, "test", code=1)
    assert report["reason"] == "unsafe_evidence_path"
    assert not list(outside.iterdir())


def test_operational_error_still_refreshes(repo):
    git(repo, "remote", "remove", "origin")
    report = invoke(repo, "start", "experiment-15", code=2)
    assert report["status"] == "error"
    assert report["before"] == report["after"]
