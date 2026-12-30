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
    gh.write_text('#!/bin/sh\n'
                  'if [ "$1" = pr ] && [ "$2" = view ]; then\n'
                  '  printf \'{"body": %s}\\n\' "${MOCK_PR_BODY:-\\"\\"}"\n'
                  '  exit 0\n'
                  'fi\n'
                  'printf "%s" "${MOCK_PRS:-[]}"\n')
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
    assert report["details"]["checklist"] == "docs/acceptance/experiment-15-test.json"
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


def feature(repo, monkeypatch, scenario="normal"):
    git(repo, "switch", "-c", "experiment-15")
    path = repo / "docs/acceptance/experiment-15.json"
    path.parent.mkdir(parents=True)
    if scenario == "late":
        git(repo, "commit", "--allow-empty", "-m", "work before checklist")
    if scenario != "absent":
        items = ["manual check", "capture"]
        if scenario == "duplicate":
            items.append("capture")
        path.write_text(json.dumps({"criteria": items, "modelling_experiment": False}))
        git(repo, "add", "docs")
        if scenario == "mixed":
            (repo / "code.py").write_text("x = 1")
            git(repo, "add", "code.py")
        git(repo, "commit", "-m", "checklist")
        if scenario in ("edit", "revert"):
            original = path.read_text()
            path.write_text('{"criteria":["manual check"]}')
            git(repo, "commit", "-am", "weaken checklist")
            if scenario == "revert":
                path.write_text(original)
                git(repo, "commit", "-am", "restore checklist")
    (repo / "work.py").write_text("x = 2")
    git(repo, "add", "work.py")
    git(repo, "commit", "-m", "new work")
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
    for invalid in ({"manual check": True}, {"manual check": True, "capture": False},
                    {"manual check": True, "capture": 1},
                    {"manual check": True, "capture": True, "extra": True}):
        record["criteria"] = invalid
        path.write_text(json.dumps(record))
        assert invoke(repo, "finish", code=1)["reason"] == "acceptance_criteria_incomplete"
    record["criteria"] = {"capture": True, "manual check": True}
    path.write_text(json.dumps(record).replace('"capture": true', '"capture": false, "capture": true'))
    assert invoke(repo, "finish", code=1)["reason"] == "duplicate_json_field"
    path.write_text(json.dumps(record))
    report = invoke(repo, "finish")
    assert report["status"] == "awaiting_approval"
    assert report["details"]["approval_required"] == "merge"
    assert report["details"]["merge_by"] == "human_owner"
    assert report["details"]["checklist_commit"] == git(repo, "rev-parse", "HEAD^")
    assert report["details"]["criteria"] == ["manual check", "capture"]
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


@pytest.mark.parametrize("scenario,reason", [
    ("absent", "checklist_must_be_first_commit"),
    ("late", "checklist_must_be_first_commit"),
    ("mixed", "checklist_must_be_first_commit"),
    ("duplicate", "invalid_checklist"),
    ("edit", "checklist_modified"),
    ("revert", "checklist_modified"),
])
def test_finish_enforces_committed_history(repo, monkeypatch, scenario, reason):
    head = feature(repo, monkeypatch, scenario)
    directory = repo / "output/evidence"
    directory.mkdir(parents=True)
    record = {"commit": head, "result": "passed"}
    (directory / "tests.json").write_text(json.dumps(record))
    record["criteria"] = {"manual check": True, "capture": True}
    (directory / "acceptance.json").write_text(json.dumps(record))
    assert invoke(repo, "finish", code=1)["reason"] == reason


def modelling_feature(repo, monkeypatch):
    git(repo, "switch", "-c", "experiment-20-pr-evidence")
    path = repo / "docs/acceptance/experiment-20-pr-evidence.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"criteria": ["geometry ok", "capture ok"]}))
    git(repo, "add", "docs")
    git(repo, "commit", "-m", "checklist")
    (repo / "work.py").write_text("x = 3")
    git(repo, "add", "work.py")
    git(repo, "commit", "-m", "new work")
    git(repo, "push", "-u", "origin", "HEAD")
    head = git(repo, "rev-parse", "HEAD")
    row = {"number": 8, "state": "OPEN", "headRefOid": head, "baseRefName": "main",
           "reviewDecision": "", "isDraft": False, "url": "example", "isCrossRepository": False}
    monkeypatch.setenv("MOCK_PRS", json.dumps([row]))
    return head, row["number"]


def sample_modelling_artifacts(repo, head, pr_number):
    run = repo / "output/multimodal/demo-run"
    png = b"\x89PNG\r\n\x1a\n"
    for path in (
        run / "angles_0.png",
        run / "tyre" / "attempt_1" / "angles_0.png",
        run / "rim" / "attempt_0" / "angles_0.png",
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(png)
    report = {
        "status": "success",
        "paid_responses": 2,
        "vision_responses": 2,
        "text_settled_cost_usd": "0.0001",
        "vision_settled_cost_usd": "0.005",
        "elapsed_seconds": 12.5,
        "modelling_seconds": 3.0,
        "assembly": {"passed": True},
        "components": {
            "tyre": {
                "corrections_applied": 1,
                "attempts": [
                    {"index": 0, "geometry": {"spec_matches": False},
                     "previews": ["attempt_0/angles_0.png"]},
                    {"index": 1, "geometry": {"spec_matches": True},
                     "decision": "accept_dimensions",
                     "previews": ["attempt_1/angles_0.png"]},
                ],
            },
            "rim": {
                "corrections_applied": 0,
                "attempts": [{
                    "index": 0, "geometry": {"spec_matches": True},
                    "decision": "accept_dimensions",
                    "previews": ["attempt_0/angles_0.png"],
                }],
            },
        },
    }
    (run / "report.json").write_text(json.dumps(report))
    base = "https://raw.githubusercontent.com/acme/repo/" + head[:7]
    images = [
        {"label": "assembly", "artifact_path": "output/multimodal/demo-run/angles_0.png",
         "url": f"{base}/assembly.png"},
        {"label": "tyre", "artifact_path": "output/multimodal/demo-run/tyre/attempt_1/angles_0.png",
         "url": f"{base}/tyre.png"},
        {"label": "rim", "artifact_path": "output/multimodal/demo-run/rim/attempt_0/angles_0.png",
         "url": f"{base}/rim.png"},
    ]
    body = "\n".join(f"![{item['label']}]({item['url']})" for item in images)
    evidence = {
        "commit": head,
        "result": "passed",
        "pr_number": pr_number,
        "artifact_report": "output/multimodal/demo-run/report.json",
        "embedded_images": images,
        "geometry_verification": {
            "assembly_passed": True,
            "components": {
                "tyre": {"spec_matches": True, "attempt_index": 1, "corrections_applied": 1},
                "rim": {"spec_matches": True, "attempt_index": 0, "corrections_applied": 0},
            },
        },
        "api_usage": {
            "text_requests": 2,
            "vision_requests": 2,
            "text_settled_usd": "0.0001",
            "vision_settled_usd": "0.005",
            "total_settled_usd": "0.0051",
            "elapsed_seconds": 12.5,
            "modelling_seconds": 3.0,
        },
        "known_limitations": ["Simulated correction path documented separately from live."],
    }
    directory = repo / "output/evidence"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "tests.json").write_text(json.dumps({"commit": head, "result": "passed"}))
    (directory / "acceptance.json").write_text(json.dumps({
        "commit": head,
        "result": "passed",
        "criteria": {"geometry ok": True, "capture ok": True},
    }))
    (directory / "pr_evidence.json").write_text(json.dumps(evidence))
    return images[0]["url"], body


def test_modelling_finish_blocks_without_pr_evidence(repo, monkeypatch):
    head, _ = modelling_feature(repo, monkeypatch)
    directory = repo / "output/evidence"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "tests.json").write_text(json.dumps({"commit": head, "result": "passed"}))
    (directory / "acceptance.json").write_text(json.dumps({
        "commit": head, "result": "passed",
        "criteria": {"geometry ok": True, "capture ok": True},
    }))
    assert invoke(repo, "finish", code=1)["reason"] == "pr_evidence_missing"


def test_modelling_finish_passes_with_pr_evidence(repo, monkeypatch):
    head, pr_number = modelling_feature(repo, monkeypatch)
    image, body = sample_modelling_artifacts(repo, head, pr_number)
    monkeypatch.setenv("MOCK_PR_BODY", json.dumps(body))
    report = invoke(repo, "finish")
    assert report["status"] == "awaiting_approval"
    assert report["details"]["modelling_experiment"] is True
    assert report["details"]["pr_evidence"]["embedded_images"] == 3
    assert report["details"]["pr_evidence"]["components"] == ["tyre", "rim"]
    assert image in body


def test_modelling_finish_blocks_geometry_mismatch(repo, monkeypatch):
    head, pr_number = modelling_feature(repo, monkeypatch)
    _, body = sample_modelling_artifacts(repo, head, pr_number)
    evidence = json.loads((repo / "output/evidence/pr_evidence.json").read_text())
    evidence["geometry_verification"]["components"]["tyre"]["attempt_index"] = 0
    (repo / "output/evidence/pr_evidence.json").write_text(json.dumps(evidence))
    monkeypatch.setenv("MOCK_PR_BODY", json.dumps(body))
    assert invoke(repo, "finish", code=1)["reason"] == "geometry_tyre_wrong_accepting_attempt"


def test_prepare_pr_evidence_command(repo, monkeypatch):
    head, pr_number = modelling_feature(repo, monkeypatch)
    sample_modelling_artifacts(repo, head, pr_number)
    publish = [
        "output/multimodal/demo-run/angles_0.png=https://raw.githubusercontent.com/acme/repo/"
        + head[:7] + "/assembly.png",
        "output/multimodal/demo-run/tyre/attempt_1/angles_0.png=https://raw.githubusercontent.com"
        "/acme/repo/" + head[:7] + "/tyre.png",
        "output/multimodal/demo-run/rim/attempt_0/angles_0.png=https://raw.githubusercontent.com"
        "/acme/repo/" + head[:7] + "/rim.png",
    ]
    report = invoke(
        repo,
        "prepare-pr-evidence",
        "--report",
        "output/multimodal/demo-run/report.json",
        "--pr",
        str(pr_number),
        "--limitation",
        "Offline correction verified.",
        *sum([["--publish", item] for item in publish], []),
    )
    assert report["status"] == "ok"
    assert (repo / "output/evidence/pr_evidence.json").is_file()
    assert (repo / "output/evidence/pr_description_snippet.md").is_file()


def test_non_modelling_finish_skips_pr_evidence(repo, monkeypatch):
    head = feature(repo, monkeypatch)
    directory = repo / "output/evidence"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "tests.json").write_text(json.dumps({"commit": head, "result": "passed"}))
    (directory / "acceptance.json").write_text(json.dumps({
        "commit": head, "result": "passed",
        "criteria": {"manual check": True, "capture": True},
    }))
    report = invoke(repo, "finish")
    assert report["details"]["modelling_experiment"] is False
    assert "pr_evidence" not in report["details"]


def test_abandoned_id_reusable_only_after_both_refs_removed(repo, monkeypatch):
    feature(repo, monkeypatch)
    plan = invoke(repo, "abandon")["details"]
    assert plan["experiment_id"] == "15"
    assert "explicit human approval" in " ".join(plan["steps"])
    git(repo, "switch", "main")
    args = ("start", "experiment-15-retry")
    assert invoke(repo, *args, code=1)["reason"] == "competing_branch:experiment-15"
    # Simulate separately approved cleanup in this disposable fixture only.
    git(repo, "branch", "-D", "experiment-15")
    assert invoke(repo, *args, code=1)["reason"] == "competing_branch:experiment-15"
    git(repo, "push", "origin", "--delete", "experiment-15")
    monkeypatch.setenv("MOCK_PRS", "[]")
    assert invoke(repo, *args)["after"]["branch"] == "experiment-15-retry"
