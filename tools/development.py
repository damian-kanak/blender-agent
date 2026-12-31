"""Coordinate one experiment in the current checkout, without merging or deleting work."""
import argparse
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile

import pr_evidence
import project_state as inspector

git = inspector.git
ERRORS = (OSError, subprocess.SubprocessError, ValueError)


class Blocked(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise Blocked(reason)


def require_checkout(state):
    require(state["branch"], "detached_head")
    require(len(state["worktrees"]) == 1, "multiple_worktrees")
    require("worktree_head_mismatch" not in state["issues"], "worktree_head_mismatch")
    require(state["dirty"] is not None, "worktree_status_unknown")
    require(not state["dirty"], "dirty_worktree")


def require_same(before, after):
    require_checkout(after)
    require((before["branch"], before["commit"]) == (after["branch"], after["commit"]),
            "checkout_changed")


@contextmanager
def exclusive(root):
    # Shared by linked checkouts. Never break an existing lock.
    common = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    lock = Path(common) / "development-orchestrator.lock"
    try:
        lock.mkdir()
    except FileExistsError:
        raise Blocked("operation_in_progress") from None
    try:
        yield
    finally:
        lock.rmdir()


def require_idle(root):
    directory = Path(git(root, "rev-parse", "--absolute-git-dir"))
    for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_START",
                   "rebase-merge", "rebase-apply", "sequencer", "index.lock"):
        require(not (directory / marker).exists(), "git_operation_in_progress:" + marker)


def experiment_id(branch):
    name = branch.lower().removeprefix("feature/").removeprefix("experiment-")
    match = re.match(r"(\d+[a-z]?)(?:[-_/]|$)", name)
    return match[1] if match else name


def heads(root):
    return {ref.removeprefix("refs/heads/"): sha
            for sha, ref in (line.split("\t") for line in
                             git(root, "ls-remote", "--heads", "origin").splitlines())}


def check_competitors(root, target, remote, starting):
    local = git(root, "for-each-ref", "--format=%(refname:strip=2)", "refs/heads").splitlines()
    for name in sorted(set(local) | set(remote)):
        if name == target and not starting:
            continue
        require(experiment_id(name) != experiment_id(target), "competing_branch:" + name)


def start(root, state, target):
    require(state["branch"] == "main", "start_requires_main")
    require(state["remote"].get("remote") == "origin" and state["remote"]["branch"] == "main",
            "unexpected_main_upstream")
    require(re.fullmatch(
        r"(?:experiment-[a-z0-9]+(?:-[a-z0-9]+)*|feature/[a-z0-9]+(?:-[a-z0-9]+)*)",
        target,
    ), "invalid_branch")
    remote = heads(root)
    require("main" in remote, "missing_origin_main")
    check_competitors(root, target, remote, starting=True)
    git(root, "fetch", "--no-tags", "--no-recurse-submodules", "origin", "refs/heads/main")
    tip = git(root, "rev-parse", "--verify", "FETCH_HEAD")
    require(tip == remote["main"], "origin_main_changed")
    require(git(root, "merge-base", state["commit"], tip) == state["commit"],
            "main_ahead_or_diverged")
    require_same(state, inspector.inspect(root))
    require_idle(root)
    if tip != state["commit"]:
        git(root, "merge", "--ff-only", "--no-overwrite-ignore", tip)
    updated = inspector.inspect(root)
    require_checkout(updated)
    require(updated["branch"] == "main" and updated["commit"] == tip, "main_update_failed")
    git(root, "switch", "--no-overwrite-ignore", "--no-track", "-c", target, tip)
    return {"base": tip, "target": target, "checklist": checklist_path(target),
            "next": "Commit only the acceptance checklist before implementation"}


def _prepare_evidence_file(root, relative_path):
    directory = root / "output" / "evidence"
    path = root / relative_path
    require(path == directory / path.name and path.parent == directory, "unsafe_evidence_path")
    require(not any(p.is_symlink() for p in (directory.parent, directory, path)),
            "unsafe_evidence_path")
    require(not git(root, "ls-files", "--", relative_path.replace("\\", "/")), "tracked_evidence")
    try:
        git(root, "check-ignore", "--quiet", "--", relative_path.replace("\\", "/"))
    except subprocess.CalledProcessError:
        raise Blocked("unignored_evidence") from None
    directory.mkdir(parents=True, exist_ok=True)
    return path


def save_tests(root, commit, result):
    path = _prepare_evidence_file(root, "output/evidence/tests.json")
    with NamedTemporaryFile("w", dir=path.parent, delete=False) as stream:
        json.dump({"commit": commit, "result": result}, stream, sort_keys=True)
        stream.write("\n")
    os.replace(stream.name, path)


def save_acceptance(root, commit, criteria, result):
    require(isinstance(criteria, dict) and criteria, "acceptance_criteria_incomplete")
    require(all(type(key) is str and type(value) is bool for key, value in criteria.items()),
            "acceptance_criteria_incomplete")
    path = _prepare_evidence_file(root, "output/evidence/acceptance.json")
    payload = {"commit": commit, "result": result, "criteria": criteria}
    with NamedTemporaryFile("w", dir=path.parent, delete=False) as stream:
        json.dump(payload, stream, sort_keys=True)
        stream.write("\n")
    os.replace(stream.name, path)


def regression(root, state):
    # An interrupted rerun must not leave a previous pass valid.
    save_tests(root, state["commit"], "pending")
    run = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=root,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         errors="replace", env={**os.environ, "PYTEST_ADDOPTS": ""})
    require_same(state, inspector.inspect(root))
    require_idle(root)
    result = "passed" if run.returncode == 0 else "failed"
    save_tests(root, state["commit"], result)
    return {"result": result, "exit_code": run.returncode,
            "summary": run.stdout.strip().split("\n")[-1][:300]}


def checklist_path(branch):
    return f"docs/acceptance/{branch}.json"


def unique_fields(pairs):
    fields = dict(pairs)
    require(len(fields) == len(pairs), "duplicate_json_field")
    return fields


def committed_checklist(root, branch, main, head, *, require_implementation=True):
    # Use ancestry, not timestamps. A side branch with an independent root
    # could contain implementation that predates the checklist.
    history = git(root, "rev-list", "--parents", f"{main}..{head}").splitlines()
    parents = {row[0]: row[1:] for row in map(str.split, history)}
    roots = [sha for sha, refs in parents.items() if parents.keys().isdisjoint(refs)]
    require(len(roots) == 1 and len(parents[roots[0]]) == 1, "ambiguous_checklist_history")
    first = roots[0]
    path = checklist_path(branch)
    files = git(root, "diff-tree", "--no-commit-id", "--no-renames", "--name-only",
                "-r", "-z", first)
    require(files == path + "\0", "checklist_must_be_first_commit")
    if require_implementation:
        require(first != head, "implementation_missing")
    edits = git(root, "rev-list", "--full-history", "--simplify-merges",
                f"{first}..{head}", "--", ":(literal)" + path)
    require(not edits, "checklist_modified")
    try:
        spec = json.loads(git(root, "show", f"{first}:{path}"), object_pairs_hook=unique_fields)
    except (ValueError, subprocess.CalledProcessError):
        raise Blocked("invalid_checklist") from None
    items = spec.get("criteria") if isinstance(spec, dict) else None
    require(isinstance(items, list) and items and all(
        isinstance(item, str) and item.strip() and item == item.strip() for item in items
    ) and len(set(items)) == len(items), "invalid_checklist")
    return first, items, spec


def verify_acceptance(root, head, criteria):
    path = root / "output/evidence/acceptance.json"
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
    require(isinstance(data, dict) and data.get("commit") == head
            and data.get("result") == "passed", "acceptance_changed")
    checks = data.get("criteria")
    require(isinstance(checks, dict) and set(checks) == set(criteria)
            and all(value is True for value in checks.values()),
            "acceptance_criteria_incomplete")


def finish(root, state):
    branch = state["branch"]
    require(branch != "main", "protected_branch")
    remote = state["remote"]
    require(remote["status"] == "synced" and remote["remote"] == "origin"
            and remote["branch"] == branch, "branch_not_synced")
    pr = state["pr"]
    require(pr["status"] == "open" and pr["matches_head"] and pr["base"] == "main"
            and not pr["draft"], "matching_open_pr_required")
    require(pr["review"] != "CHANGES_REQUESTED", "changes_requested")
    for kind in ("tests", "acceptance"):
        record = state["evidence"][kind]
        require(record["status"] == "current", kind + "_" + record["status"])
        require(record["result"] == "passed", kind + "_" + record["result"])
    remote_heads = heads(root)
    check_competitors(root, branch, remote_heads, starting=False)
    require(remote_heads.get(branch) == state["commit"], "remote_head_changed")
    main = remote_heads.get("main")
    require(main and main != state["commit"], "missing_base_or_empty_branch")
    try:
        git(root, "merge-base", "--is-ancestor", main, state["commit"])
    except subprocess.CalledProcessError:
        raise Blocked("update_from_origin_main") from None
    first, criteria, spec = committed_checklist(root, branch, main, state["commit"])
    verify_acceptance(root, state["commit"], criteria)
    pr_review = None
    if pr_evidence.is_modelling_experiment(branch, spec):
        record = state["evidence"].get("pr_evidence", {"status": "missing"})
        require(record["status"] == "current", "pr_evidence_" + record["status"])
        require(record["result"] == "passed", "pr_evidence_" + record["result"])
        try:
            pr_review = pr_evidence.verify_modelling_pr_evidence(
                root, state["commit"], branch, spec, pr,
            )
        except pr_evidence.EvidenceError as error:
            raise Blocked(str(error)) from error
    details = {"criteria": criteria, "checklist_commit": first, "merge_by": "human_owner",
                 "base": main, "pr": pr["number"],
                 "approval_required": "merge", "commit": state["commit"],
                 "modelling_experiment": pr_evidence.is_modelling_experiment(branch, spec)}
    if pr_review is not None:
        details["pr_evidence"] = pr_review
    return details


def abandon(state):
    require(state["branch"] != "main", "protected_branch")
    require(state["pr"]["status"] != "merged", "already_merged")
    require(state["pr"].get("matches_head") is not False, "pr_head_mismatch")
    return {"preserve": state["commit"], "branch": state["branch"],
            "backup_confirmed": (state["remote"]["status"] == "synced"
                                 and state["remote"]["remote"] == "origin"
                                 and state["remote"]["branch"] == state["branch"]),
            "pr": state["pr"].get("number"), "approval_required": "close_or_discard",
            "experiment_id": experiment_id(state["branch"]),
            "steps": ["Verify a recoverable backup", "Review PR and unique commits",
                      "Obtain explicit human approval for closure and branch deletion",
                      "Reuse the ID only after all conflicting local and origin branches are gone"]}


def prepare_pr_evidence(root, state, options):
    head = options.get("commit") or state["commit"]
    limitations = options.get("limitations") or [
        "Controlled correction may be verified offline; see experiment notes.",
    ]
    publish = {}
    for item in options.get("publish") or []:
        path, url = item.split("=", 1)
        publish[path.replace("\\", "/")] = url
    try:
        record, description = pr_evidence.prepare_from_report(
            root, head, options["pr"], options["report"], limitations, publish,
        )
        evidence_path, snippet_path = pr_evidence.write_prepared_evidence(
            root, record, description,
        )
        _, report = pr_evidence.load_artifact_report(root, record)
        pr_evidence.verify_geometry(root, record, report)
        pr_evidence.verify_api_usage(record, report)
        report_path, _ = pr_evidence.load_artifact_report(root, record)
        pr_evidence.verify_embedded_images(root, record, None, report_path)
    except pr_evidence.EvidenceError as error:
        raise Blocked(str(error)) from error
    return {
        "commit": head,
        "pr_number": options["pr"],
        "artifact_report": record["artifact_report"],
        "pr_evidence": str(evidence_path.relative_to(root)),
        "pr_description_snippet": str(snippet_path.relative_to(root)),
    }


def perform(root, operation, before, target, options=None):
    if operation == "status":
        return "ok", {}
    require_idle(root)
    if operation == "start":
        return "ok", start(root, before, target)
    if operation == "test":
        details = regression(root, before)
        return ("failed" if details["exit_code"] else "ok"), details
    if operation == "finish":
        return "awaiting_approval", finish(root, before)
    if operation == "abandon":
        return "awaiting_approval", abandon(before)
    if operation == "prepare-pr-evidence":
        return "ok", prepare_pr_evidence(root, before, options or {})
    raise ValueError("Unknown operation")


def verify(root, operation, before, after, details):
    if operation == "status":
        return
    require_idle(root)
    if operation == "start":
        require_checkout(after)
        require(after["branch"] == details["target"] and after["commit"] == details["base"],
                "unexpected_start_state")
        require(after["remote"]["status"] == "missing_remote_branch", "remote_branch_conflict")
        return
    require_same(before, after)
    if operation == "test":
        tests = after["evidence"]["tests"]
        require(tests["status"] == "current" and tests["result"] == details["result"],
                "test_evidence_changed")
    elif operation == "finish":
        require(finish(root, after) == details, "readiness_changed")
    elif operation == "abandon":
        require(abandon(after) == details, "closure_plan_changed")


def operate(root, operation, target=None, online=False, options=None):
    live = online or operation in ("start", "finish", "abandon")
    report = {"operation": operation, "status": "error", "before": None, "after": None}
    try:
        before = report["before"] = inspector.inspect(root, live)
        if operation != "status":
            require_checkout(before)
        with exclusive(root) if operation != "status" else nullcontext():
            if operation != "status":
                require_same(before, inspector.inspect(root))
            status, details = perform(root, operation, before, target, options)
            after = report["after"] = inspector.inspect(root, live)
            verify(root, operation, before, after, details)
            report["status"] = status
            if details:
                report["details"] = details
    except Blocked as error:
        report.update(status="blocked", reason=str(error))
    except ERRORS as error:
        report.update(status="error", reason=str(error))
    finally:
        if report["after"] is None:
            try:
                report["after"] = inspector.inspect(root, live)
            except ERRORS as error:
                report.update(status="error", reason="refresh_failed: " + str(error))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    commands.add_parser("status").add_argument("--online", action="store_true")
    commands.add_parser("start").add_argument("branch")
    for name in ("test", "finish", "abandon"):
        commands.add_parser(name)
    prepare = commands.add_parser(
        "prepare-pr-evidence",
        help="Build pr_evidence.json and a PR description snippet from a run report",
    )
    prepare.add_argument("--report", required=True,
                         help="Path to output/.../report.json relative to repo root")
    prepare.add_argument("--pr", type=int, required=True)
    prepare.add_argument("--commit", help="Tested commit SHA (defaults to HEAD)")
    prepare.add_argument("--limitation", action="append", dest="limitations")
    prepare.add_argument(
        "--publish", action="append",
        help="Map artifact_path=published raw GitHub URL for each embedded image",
    )
    args = parser.parse_args()
    options = None
    if args.operation == "prepare-pr-evidence":
        options = {
            "report": args.report,
            "pr": args.pr,
            "commit": args.commit,
            "limitations": args.limitations,
            "publish": args.publish,
        }
    try:
        root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel"))
        report = operate(root, args.operation, getattr(args, "branch", None),
                         getattr(args, "online", False), options)
    except ERRORS as error:
        report = {"operation": args.operation, "status": "error", "reason": str(error)}
    print(json.dumps(report, sort_keys=True, separators=(",", ":")))
    return {"ok": 0, "awaiting_approval": 0, "blocked": 1, "failed": 1, "error": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
