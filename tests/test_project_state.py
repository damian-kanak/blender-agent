import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "project_state.py"


def git(root, *args):
    return subprocess.check_output(
        ["git", "-c", "user.name=Inspector", "-c", "user.email=test@example.org",
         "-c", "commit.gpgsign=false", *args], cwd=root, text=True,
    ).strip()


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo with spaces"
    root.mkdir()
    git(root, "init", "-b", "main")
    (root / ".gitignore").write_text("output/\n")
    git(root, "add", ".gitignore")
    git(root, "commit", "-m", "base")
    return root


def run(root, *args):
    return subprocess.check_output([sys.executable, SCRIPT, *args], cwd=root)


def test_deterministic_and_read_only(repo):
    (repo / "untracked file").write_text("keep")
    (repo / ".gitignore").write_text("output/\n.cache/\n")
    git(repo, "add", ".gitignore")
    with (repo / ".gitignore").open("a") as handle:
        handle.write("build/\n")
    first = run(repo)
    assert not (repo / "output").exists()
    assert first == run(repo, "--write") == run(repo)
    assert first == (repo / "output/project_state.json").read_bytes()
    assert (repo / "untracked file").read_text() == "keep"
    report = json.loads(first)
    assert report["dirty"] and report["changes"] == ["?? untracked file", "MM .gitignore"]
    assert report["branch"] == "main"
    assert report["commit"] == git(repo, "rev-parse", "HEAD")
    assert report["pr"]["status"] == "not_checked"
    assert "no_upstream" in report["issues"]
    assert report["remote"]["status"] == "no_cached_ref"
    assert report["evidence"]["tests"]["status"] == "missing"


def test_detached_linked_worktree(repo, tmp_path):
    linked = tmp_path / "other tree"
    git(repo, "worktree", "add", "--detach", str(linked))
    report = json.loads(run(linked))
    assert report["branch"] is None and not report["dirty"]
    assert "detached_head" in report["issues"]
    assert len(report["worktrees"]) == 2
    assert [w["path"] for w in report["worktrees"] if w["current"]] == [str(linked.resolve())]


def test_remote_divergence_without_fetching(repo, tmp_path):
    remote = tmp_path / "remote.git"
    git(repo, "init", "--bare", str(remote))
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-u", "origin", "main")
    assert json.loads(run(repo))["remote"]["status"] == "synced"
    git(repo, "commit", "--allow-empty", "-m", "local")
    assert json.loads(run(repo))["remote"]["status"] == "ahead"
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "switch", "-c", "other", "HEAD~1")
    git(repo, "branch", "--set-upstream-to=origin/main")
    assert json.loads(run(repo))["remote"]["status"] == "behind"
    git(repo, "commit", "--allow-empty", "-m", "other")
    state = json.loads(run(repo))["remote"]
    assert state["status"] == "diverged"
    assert state["ahead"] == state["behind"] == 1


def test_evidence_is_commit_specific(repo):
    directory = repo / "output/evidence"
    directory.mkdir(parents=True)
    head = git(repo, "rev-parse", "HEAD")
    tests = directory / "tests.json"
    tests.write_text(json.dumps({"commit": head, "result": "passed"}))
    acceptance = directory / "acceptance.json"
    acceptance.write_text(json.dumps({"commit": head, "result": "failed"}))
    report = json.loads(run(repo))
    assert report["evidence"]["tests"]["status"] == "current"
    assert "acceptance_failed" in report["issues"]
    git(repo, "commit", "--allow-empty", "-m", "new")
    report = json.loads(run(repo))
    assert report["evidence"]["tests"] == {"commit": head, "result": "passed", "status": "stale"}
    assert "tests_stale" in report["issues"]
    tests.write_text("{")
    acceptance.write_text('{"result":"passed"}')
    legacy = repo / "output/orchestration/old"
    legacy.mkdir(parents=True)
    (legacy / "report.json").write_text('{"status":"needs_visual_review"}')
    report = json.loads(run(repo))
    assert "tests_invalid" in report["issues"]
    assert "acceptance_unverified" in report["issues"]
    assert report["unverified_orchestration"][0]["status"] == "unverified"


def test_online_pr_mismatch_and_unavailable(repo, tmp_path, monkeypatch):
    remote = tmp_path / "remote.git"
    git(repo, "init", "--bare", str(remote))
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-u", "origin", "main")
    gh = tmp_path / "gh"
    row = {"number": 8, "state": "OPEN", "headRefOid": "a" * 40, "baseRefName": "main",
           "reviewDecision": "", "isDraft": True, "url": "example", "isCrossRepository": False}
    gh.write_text("#!/bin/sh\necho '" + json.dumps([row]) + "'\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    report = json.loads(run(repo, "--online"))
    assert report["remote"]["status"] == "synced"
    assert report["pr"]["draft"] and "pr_head_mismatch" in report["issues"]
    gh.write_text("#!/bin/sh\nexit 1\n")
    assert json.loads(run(repo, "--online"))["pr"]["status"] == "unavailable"


def test_report_does_not_follow_symlink(repo):
    (repo / "output").mkdir()
    path = repo / "output/project_state.json"
    path.symlink_to(repo / ".gitignore")
    with pytest.raises(subprocess.CalledProcessError) as error:
        run(repo, "--write")
    assert error.value.returncode == 2
    assert path.is_symlink()
    assert (repo / ".gitignore").read_text() == "output/\n"


@pytest.mark.parametrize("kind", ["staged", "unstaged", "untracked"])
def test_dirty_linked_tree_is_distinct_from_current(repo, tmp_path, kind):
    linked = tmp_path / "linked checkout"
    git(repo, "worktree", "add", "-b", "feature", str(linked))
    clean = json.loads(run(repo))
    assert "multiple_worktrees" in clean["issues"]
    assert "dirty_linked_worktree" not in clean["issues"]
    assert all(tree["dirty"] is False for tree in clean["worktrees"])

    path = linked / ("new file" if kind == "untracked" else ".gitignore")
    path.write_text("local edits")
    if kind == "staged":
        git(linked, "add", ".gitignore")
    before = git(linked, "status", "--porcelain")
    first = run(repo)
    assert first == run(repo)
    report = json.loads(first)
    assert report["dirty"] is False and report["changes"] == []
    assert "dirty_linked_worktree" in report["issues"]
    assert "dirty_worktree" not in report["issues"]
    for tree in report["worktrees"]:
        assert tree["dirty"] is (not tree["current"])
    assert git(linked, "status", "--porcelain") == before
    assert path.read_text() == "local edits"
    reverse = json.loads(run(linked))
    assert "dirty_worktree" in reverse["issues"]
    assert "dirty_linked_worktree" not in reverse["issues"]


def test_inaccessible_worktree_is_unknown_and_preserved(repo, tmp_path):
    linked = tmp_path / "unavailable"
    git(repo, "worktree", "add", "--detach", str(linked))
    linked.rename(tmp_path / "offline")
    before = git(repo, "worktree", "list", "--porcelain")
    report = json.loads(run(repo))
    assert {"multiple_worktrees", "worktree_status_unknown", "prunable_worktree"} <= set(report["issues"])
    assert "dirty_linked_worktree" not in report["issues"]
    assert report["dirty"] is False
    other, = [tree for tree in report["worktrees"] if not tree["current"]]
    assert other["dirty"] is None
    assert not linked.exists()
    assert git(repo, "worktree", "list", "--porcelain") == before


def test_patch_generation_runs_empty_when_review_missing(repo):
    report = json.loads(run(repo))
    assert report["patch_generation_runs"] == []


def test_patch_generation_runs_discover_run_and_legacy_root(repo):
    review = repo / "output/feature_patch_review/runs/20260101T120000-abc123"
    review.mkdir(parents=True)
    (review / "preparation.json").write_text(json.dumps({
        "status": "patch_prepared",
        "patch_billing": {
            "billing_mode": "live",
            "settled_cost_usd": "0.00061",
            "paid_responses": 1,
        },
    }))
    (review / "generated.patch").write_text("diff --git a/x b/x\n")
    legacy = repo / "output/feature_patch_review"
    (legacy / "preparation.json").write_text(json.dumps({
        "status": "estimate_only",
        "estimate": {"billing_mode": "simulated", "estimated_cost_usd": "0.00"},
    }))
    report = json.loads(run(repo))
    runs = {row["run"]: row for row in report["patch_generation_runs"]}
    assert set(runs) == {"20260101T120000-abc123", "_review_root"}
    prepared = runs["20260101T120000-abc123"]
    assert prepared["record_status"] == "ok"
    assert prepared["status"] == "patch_prepared"
    assert prepared.get("failure_reason") is None
    assert prepared["cost"]["status"] == "recorded"
    assert prepared["cost"]["settled_cost_usd"] == "0.00061"
    assert prepared["artifacts"]["generated_patch"].endswith("generated.patch")
    estimate = runs["_review_root"]
    assert estimate["cost"]["status"] == "estimate_only"


def test_patch_generation_runs_malformed_and_missing_preparation(repo):
    review = repo / "output/feature_patch_review/runs/bad-run"
    review.mkdir(parents=True)
    (review / "preparation.json").write_text("{not json")
    empty = repo / "output/feature_patch_review/runs/empty-run"
    empty.mkdir(parents=True)
    (empty / "model_patch_diagnostics.json").write_text('{"patch_validation_failure":"invalid_patch"}')
    report = json.loads(run(repo))
    runs = {row["run"]: row for row in report["patch_generation_runs"]}
    assert runs["bad-run"]["record_status"] == "malformed"
    assert runs["bad-run"]["detail"] == "preparation_unreadable"
    assert runs["empty-run"]["record_status"] == "partial"
    assert runs["empty-run"]["records"]["diagnostics"]["failure_reason"] == "invalid_patch"


def test_patch_generation_runs_never_embeds_model_response(repo):
    review = repo / "output/feature_patch_review/runs/failed-live"
    review.mkdir(parents=True)
    (review / "preparation.json").write_text(json.dumps({
        "status": "patch_failed",
        "failure_reason": "invalid_patch",
        "patch_billing": {"billing_mode": "live", "settled_cost_usd": "0.01", "paid_responses": 1},
    }))
    (review / "model_patch_diagnostics.json").write_text(json.dumps({
        "patch_validation_failure": "invalid_patch",
        "raw_model_response_redacted": "diff --git a/secret",
        "input_tokens": 10,
    }))
    payload = run(repo).decode()
    assert "raw_model_response" not in payload
    assert "diff --git a/secret" not in payload
    runs = json.loads(payload)["patch_generation_runs"]
    failed, = [row for row in runs if row["run"] == "failed-live"]
    assert failed["records"]["diagnostics"]["record_status"] == "ok"
    assert failed["failure_reason"] == "invalid_patch"
    assert failed["records"]["diagnostics"]["failure_reason"] == "invalid_patch"


def test_patch_generation_runs_include_recovery_artifacts(repo):
    review = repo / "output/feature_patch_review/runs/recovered"
    review.mkdir(parents=True)
    (review / "preparation.json").write_text(json.dumps({"status": "patch_failed"}))
    (review / "patch_recovery.json").write_text('{"patch_applicable": true}')
    (review / "recovered_canonical.patch").write_text("diff --git a/a b/a\n")
    report = json.loads(run(repo))
    row, = [r for r in report["patch_generation_runs"] if r["run"] == "recovered"]
    assert row["artifacts"]["patch_recovery"].endswith("patch_recovery.json")
    assert row["artifacts"]["recovered_canonical_patch"].endswith("recovered_canonical.patch")
    assert "diff --git" not in json.dumps(report)


def test_patch_generation_runs_symlink_and_broken_artifacts(repo, tmp_path):
    outside = tmp_path / "outside-secret.patch"
    outside.write_text("top secret")
    review = repo / "output/feature_patch_review/runs/symlinked"
    review.mkdir(parents=True)
    (review / "preparation.json").write_text(json.dumps({"status": "patch_prepared"}))
    (review / "generated.patch").symlink_to(outside)
    in_repo = repo / "output/in-repo.patch"
    in_repo.parent.mkdir(parents=True, exist_ok=True)
    in_repo.write_text("diff --git\n")
    (review / "recovered_canonical.patch").symlink_to(in_repo)
    report = json.loads(run(repo))
    assert report["branch"] == "main"
    row, = [r for r in report["patch_generation_runs"] if r["run"] == "symlinked"]
    assert row["record_status"] == "ok"
    assert "generated_patch:symlink_outside_repo" in row["artifact_issues"]
    assert "recovered_canonical_patch" in row["artifacts"]
    assert "recovered_canonical_patch:symlink" in row["artifact_issues"]
    assert "top secret" not in json.dumps(report)


def test_patch_generation_symlinked_preparation_outside_repo(repo, tmp_path):
    outside = tmp_path / "prep.json"
    outside.write_text(json.dumps({"status": "patch_prepared"}))
    review = repo / "output/feature_patch_review/runs/outside-prep"
    review.mkdir(parents=True)
    (review / "preparation.json").symlink_to(outside)
    report = json.loads(run(repo))
    row, = [r for r in report["patch_generation_runs"] if r["run"] == "outside-prep"]
    assert row["record_status"] == "malformed"
    assert row["detail"] == "preparation_symlink_outside_repo"


def test_legacy_review_root_independent_artifact_records(repo):
    review = repo / "output/feature_patch_review"
    review.mkdir(parents=True)
    (review / "preparation.json").write_text(json.dumps({
        "feature": "wheel_full_assembly_capture",
        "branch": "experiment-20b-first-real-feature",
        "head": "4679c47c1db720d25d07e8cefdee2a66eb3e6606",
        "estimate": {"billing_mode": "live", "estimated_cost_usd": "0.0023438"},
        "patch_billing": None,
    }))
    (review / "model_patch_diagnostics.json").write_text(json.dumps({
        "patch_validation_failure": "invalid_patch",
        "input_tokens": 2387,
        "output_tokens": 735,
        "raw_model_response_redacted": "diff --git a/leak",
    }))
    (review / "patch_recovery.json").write_text(json.dumps({
        "patch_applicable": True,
        "original_patch_validation_failure": "invalid_patch",
        "recovery_method": "git_apply_recount_then_diff_head",
        "source_head": "4679c47c1db720d25d07e8cefdee2a66eb3e6606",
        "recovered_canonical_patch": "diff --git a/secret b/secret\\n+leaked",
    }))
    payload = run(repo).decode()
    report = json.loads(payload)
    row, = [r for r in report["patch_generation_runs"] if r["run"] == "_review_root"]
    assert row["record_status"] == "partial"
    assert row["provenance"] == "legacy_review_root_artifacts_not_assumed_same_request"
    assert row["records"]["preparation"]["detail"] == "preparation_status_missing"
    assert row["records"]["preparation"]["cost"]["status"] == "unknown"
    assert row["records"]["diagnostics"]["failure_reason"] == "invalid_patch"
    assert row["records"]["diagnostics"]["cost"]["status"] == "unknown"
    assert row["records"]["recovery"]["outcome"] == "recovered"
    assert row["records"]["recovery"]["failure_reason"] == "invalid_patch"
    assert "recovered_canonical_patch" not in payload
    assert "leaked" not in payload
    assert "diff --git a/secret" not in payload


def test_patch_generation_rejects_external_run_directory_symlink(repo, tmp_path):
    external = tmp_path / "external_run"
    external.mkdir()
    (external / "preparation.json").write_text(
        json.dumps({"status": "patch_prepared", "label": "external-secret-marker"}),
    )
    runs = repo / "output/feature_patch_review/runs"
    runs.mkdir(parents=True)
    (runs / "external-link").symlink_to(external)
    report = json.loads(run(repo))
    assert report["commit"] == git(repo, "rev-parse", "HEAD")
    row, = [r for r in report["patch_generation_runs"] if r["run"] == "external-link"]
    assert row["record_status"] == "malformed"
    assert row["detail"] in {"run_directory_outside_repo", "run_directory_symlink_outside_repo"}
    assert row["artifacts"] == {}
    assert "external-secret-marker" not in json.dumps(report)


def test_replaced_checkout_is_not_mistaken_for_clean_worktree(repo, tmp_path):
    linked = tmp_path / "replaced"
    git(repo, "worktree", "add", "--detach", str(linked))
    linked.rename(tmp_path / "original")
    git(repo, "init", "-b", "different", str(linked))
    report = json.loads(run(repo))
    assert "worktree_status_unknown" in report["issues"]
    assert [w["dirty"] for w in report["worktrees"] if not w["current"]] == [None]
