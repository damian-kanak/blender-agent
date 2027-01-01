"""Read-only Git inspection. Only --write publishes the generated report."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile


def command(root, *args, reject_warnings=False):
    result = subprocess.run(
        args, cwd=root, capture_output=True, check=True, timeout=20,
        env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0",
             "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1"},
    )
    # Git can exit successfully even when it cannot enumerate part of a tree.
    if reject_warnings and result.stderr:
        raise subprocess.SubprocessError("Incomplete worktree status")
    return result.stdout.decode("utf-8", "surrogateescape").rstrip("\n")


def git(root, *args):
    return command(root, "git", "--no-optional-locks", *args)


def changes_at(path):
    try:
        raw = command(path, "git", "--no-optional-locks", "status", "--porcelain=v1",
                      "--no-renames", "-z", "-uall", reject_warnings=True)
    except (OSError, subprocess.SubprocessError):
        return None
    return sorted(raw.rstrip("\0").split("\0")) if raw else []


def linked_dirty(path, common):
    try:
        # A stale registration may point inside a parent repo or at another clone.
        identity = git(path, "rev-parse", "--show-toplevel", "--path-format=absolute",
                       "--git-common-dir")
        if identity != f"{path}\n{common}":
            return None
    except (OSError, subprocess.SubprocessError):
        return None
    changes = changes_at(path)
    return None if changes is None else bool(changes)


def worktrees(root, current_dirty):
    common = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    records = git(root, "worktree", "list", "--porcelain", "-z")
    result = []
    for record in records.strip("\0").split("\0\0"):
        fields = dict(item.partition(" ")[::2] for item in record.split("\0"))
        path = Path(fields["worktree"])
        current = path == root
        dirty = current_dirty if current else linked_dirty(path, common)
        result.append({
            "path": fields["worktree"], "commit": fields.get("HEAD"),
            "branch": fields.get("branch", "").removeprefix("refs/heads/") or None,
            "current": current, "dirty": dirty,
            "prunable": "prunable" in fields,
        })
    return sorted(result, key=lambda row: row["path"])


def remote_state(root, branch, head, online):
    if not branch:
        return {"status": "detached"}
    tracking = git(root, "for-each-ref", "--format=%(upstream:remotename)%00"
                   "%(upstream:remoteref)%00%(upstream)", "refs/heads/" + branch)
    remote, ref, cached = tracking.split("\0")[:3]
    state = {"upstream": cached.removeprefix("refs/remotes/") or None,
             "source": "live" if online else "cached"}
    if not cached:
        remote, ref, cached = "origin", "refs/heads/" + branch, "refs/remotes/origin/" + branch
    state["remote"] = remote
    state["branch"] = ref.removeprefix("refs/heads/")
    try:
        if online:
            line = git(root, "ls-remote", "--refs", "--", remote, ref)
            if not line:
                return dict(state, status="missing_remote_branch")
            commit = line.split()[0]
        else:
            commit = git(root, "rev-parse", "--verify", "--quiet", cached)
    except (OSError, subprocess.SubprocessError):
        return dict(state, status="unavailable" if online else "no_cached_ref")

    state["commit"] = commit
    try:
        ahead, behind = map(int, git(root, "rev-list", "--left-right", "--count",
                                     head + "..." + commit).split())
    except subprocess.CalledProcessError:
        # ls-remote may advertise an object we do not have. Never fetch it.
        return dict(state, status="different_unknown_history")
    if ahead and behind:
        status = "diverged"
    elif ahead:
        status = "ahead"
    elif behind:
        status = "behind"
    else:
        status = "synced"
    return dict(state, status=status, ahead=ahead, behind=behind)


def pull_request(root, branch, head, online):
    if not branch:
        return {"status": "detached"}
    if not online:
        return {"status": "not_checked"}
    try:
        data = command(root, "gh", "pr", "list", "--state", "all", "--head", branch,
                       "--json", "number,state,isDraft,headRefOid,baseRefName,url,"
                       "reviewDecision,isCrossRepository")
        rows = [row for row in json.loads(data) if not row["isCrossRepository"]]
        if not rows:
            return {"status": "none"}
        row = max(rows, key=lambda r: (r["state"] == "OPEN", r["number"]))
        return {"status": row["state"].lower(), "number": row["number"],
                "draft": row["isDraft"], "base": row["baseRefName"], "url": row["url"],
                "review": row["reviewDecision"] or None, "commit": row["headRefOid"],
                "matches_head": row["headRefOid"] == head}
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return {"status": "unavailable"}


def evidence(path, head):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        commit = data.get("commit")
        result = data["result"]
        if result not in ("passed", "failed", "pending"):
            raise ValueError
        if commit is None:
            return {"status": "unverified", "result": result}
        if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", commit):
            raise ValueError
        return {"status": "current" if commit == head else "stale",
                "commit": commit, "result": result}
    except FileNotFoundError:
        return {"status": "missing"}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {"status": "invalid"}


PATCH_GENERATION_REVIEW_DIR = Path("output/feature_patch_review")
PATCH_GENERATION_RUNS_DIR = PATCH_GENERATION_REVIEW_DIR / "runs"
_PATCH_ARTIFACT_FILES = {
    "preparation.json": "preparation",
    "source_fingerprints.json": "source_fingerprints",
    "generated.patch": "generated_patch",
    "model_patch_diagnostics.json": "model_patch_diagnostics",
    "patch_recovery.json": "patch_recovery",
    "recovered_canonical.patch": "recovered_canonical_patch",
}


def _within_repo(root, path):
    try:
        resolved = path.resolve()
    except OSError:
        return False
    base = root.resolve()
    return str(resolved).startswith(str(base) + os.sep) or resolved == base


def _repo_relative(root, path):
    base = root.resolve()
    resolved = path.resolve()
    if not _within_repo(root, resolved):
        raise ValueError("artifact outside repository")
    return resolved.relative_to(base).as_posix()


def _logical_repo_relative(root, path):
    if not _within_repo(root, path):
        raise ValueError("artifact outside repository")
    return path.relative_to(root.resolve()).as_posix()


def _validate_run_directory(root, entry):
    try:
        logical = entry.resolve()
    except OSError:
        return "run_directory_unresolvable"
    if not _within_repo(root, logical):
        return "run_directory_outside_repo"
    if entry.is_symlink():
        if not logical.is_dir():
            return "run_directory_symlink_not_directory"
        return "run_directory_symlink"
    if not logical.is_dir():
        return "run_directory_not_directory"
    return None


def _cost_summary(preparation):
    billing = preparation.get("patch_billing")
    if isinstance(billing, dict) and billing:
        settled = billing.get("settled_cost_usd")
        paid = billing.get("paid_responses")
        mode = billing.get("billing_mode")
        if settled is None and paid is None:
            return {"status": "missing"}
        return {
            "status": "recorded",
            "billing_mode": mode if isinstance(mode, str) else None,
            "settled_cost_usd": str(settled) if settled is not None else None,
            "paid_responses": paid if isinstance(paid, int) else None,
        }
    estimate = preparation.get("estimate")
    if isinstance(estimate, dict) and estimate.get("billing_mode"):
        return {
            "status": "estimate_only",
            "billing_mode": estimate.get("billing_mode"),
            "estimated_maximum_cost_usd": estimate.get("estimated_maximum_cost_usd")
            or estimate.get("estimated_cost_usd"),
        }
    return {"status": "missing"}


def _artifact_inventory(root, run_dir):
    paths = {}
    issues = []
    for name, key in _PATCH_ARTIFACT_FILES.items():
        candidate = run_dir / name
        if not candidate.exists():
            continue
        if candidate.is_symlink():
            try:
                resolved = candidate.resolve()
            except OSError:
                issues.append(f"{key}:symlink_unresolvable")
                continue
            if not _within_repo(root, resolved):
                issues.append(f"{key}:symlink_outside_repo")
                continue
            if resolved.is_dir():
                issues.append(f"{key}:symlink_directory")
                continue
            if not resolved.is_file():
                issues.append(f"{key}:symlink_not_file")
                continue
            try:
                paths[key] = _logical_repo_relative(root, candidate)
            except ValueError:
                issues.append(f"{key}:outside_repo")
            else:
                issues.append(f"{key}:symlink")
            continue
        if candidate.is_dir():
            issues.append(f"{key}:artifact_directory")
            continue
        if not candidate.is_file():
            issues.append(f"{key}:not_a_file")
            continue
        if not _within_repo(root, candidate.resolve()):
            issues.append(f"{key}:outside_repo")
            continue
        try:
            paths[key] = _logical_repo_relative(root, candidate)
        except ValueError:
            issues.append(f"{key}:outside_repo")
        except OSError:
            issues.append(f"{key}:unreadable")
    return paths, issues


def _load_preparation(root, path):
    if path.is_symlink():
        try:
            path = path.resolve()
        except OSError:
            return None, "preparation_symlink_unresolvable"
        if not _within_repo(root, path):
            return None, "preparation_symlink_outside_repo"
        if path.is_dir():
            return None, "preparation_symlink_directory"
    elif not _within_repo(root, path.resolve()):
        return None, "preparation_outside_repo"
    if not path.is_file():
        return None, "preparation_missing"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, "preparation_unreadable"
    if not isinstance(data, dict):
        return None, "preparation_not_object"
    status = data.get("status")
    if not isinstance(status, str) or not status.strip():
        return None, "preparation_status_missing"
    return data, None


def _diagnostics_record_status(root, run_dir):
    path = run_dir / "model_patch_diagnostics.json"
    if not path.exists():
        return None, None
    if path.is_symlink():
        try:
            path = path.resolve()
        except OSError:
            return "malformed", "diagnostics_symlink_unresolvable"
        if not _within_repo(root, path):
            return "malformed", "diagnostics_symlink_outside_repo"
    if not path.is_file():
        return "malformed", "diagnostics_not_file"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "malformed", "diagnostics_unreadable"
    if not isinstance(data, dict):
        return "malformed", "diagnostics_not_object"
    if not isinstance(data.get("patch_validation_failure"), str):
        return "malformed", "diagnostics_validation_failure_missing"
    return "present", None


def _attach_artifact_metadata(record, paths, issues):
    record["artifacts"] = paths
    if issues:
        record["artifact_issues"] = issues
    return record


def _patch_generation_run_record(root, run_id, run_dir):
    rejection = _validate_run_directory(root, run_dir)
    if rejection:
        return {
            "run": run_id,
            "record_status": "malformed",
            "detail": rejection,
            "artifacts": {},
        }
    paths, artifact_issues = _artifact_inventory(root, run_dir)
    preparation_path = run_dir / "preparation.json"
    if not preparation_path.exists():
        return _attach_artifact_metadata({
            "run": run_id,
            "record_status": "missing",
            "detail": "preparation_missing",
        }, paths, artifact_issues)
    preparation, error = _load_preparation(root, preparation_path)
    if error:
        return _attach_artifact_metadata({
            "run": run_id,
            "record_status": "malformed",
            "detail": error,
        }, paths, artifact_issues)
    failure = preparation.get("failure_reason")
    if failure is None:
        failure = preparation.get("patch_validation_failure")
    if failure is not None and not isinstance(failure, str):
        failure = None
        detail = "failure_reason_invalid"
    else:
        detail = None
    diagnostics_flag, diagnostics_error = _diagnostics_record_status(root, run_dir)
    record = {
        "run": run_id,
        "record_status": "ok",
        "status": preparation["status"],
        "failure_reason": failure,
        "cost": _cost_summary(preparation),
    }
    if detail:
        record["record_status"] = "malformed"
        record["detail"] = detail
    if diagnostics_error:
        record["record_status"] = "malformed"
        record["detail"] = diagnostics_error
    elif diagnostics_flag == "present":
        record["diagnostics"] = "present"
    return _attach_artifact_metadata(record, paths, artifact_issues)


def patch_generation_runs(root):
    review_base = root / PATCH_GENERATION_REVIEW_DIR
    if not review_base.is_dir():
        return []
    runs = []
    runs_root = review_base / PATCH_GENERATION_RUNS_DIR.name
    if runs_root.is_dir():
        try:
            entries = sorted(runs_root.iterdir(), key=lambda p: p.name)
        except OSError:
            runs.append({
                "run": "_runs_root",
                "record_status": "malformed",
                "detail": "runs_root_unreadable",
                "artifacts": {},
            })
            entries = []
        for entry in entries:
            rejection = _validate_run_directory(root, entry)
            if rejection:
                runs.append({
                    "run": entry.name,
                    "record_status": "malformed",
                    "detail": rejection,
                    "artifacts": {},
                })
                continue
            try:
                runs.append(_patch_generation_run_record(root, entry.name, entry))
            except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
                runs.append({
                    "run": entry.name,
                    "record_status": "malformed",
                    "detail": "run_inspection_failed",
                    "artifacts": {},
                })
    legacy_preparation = review_base / "preparation.json"
    if legacy_preparation.exists():
        rejection = _validate_run_directory(root, review_base)
        if rejection:
            runs.append({
                "run": "_review_root",
                "record_status": "malformed",
                "detail": rejection,
                "artifacts": {},
            })
        else:
            try:
                runs.append(_patch_generation_run_record(root, "_review_root", review_base))
            except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
                runs.append({
                    "run": "_review_root",
                    "record_status": "malformed",
                    "detail": "run_inspection_failed",
                    "artifacts": {},
                })
    return runs


def legacy_runs(root):
    runs = []
    for path in sorted(root.glob("output/orchestration/*/report.json")):
        try:
            status = json.loads(path.read_text(encoding="utf-8"))["status"]
            if not isinstance(status, str):
                raise ValueError
        except (OSError, ValueError, TypeError, KeyError):
            status = "invalid"
        runs.append({"run": path.parent.name, "result": status, "status": "unverified"})
    return runs


def inspect(root, online=False):
    root = root.resolve()
    head = git(root, "rev-parse", "--verify", "HEAD")
    branch = git(root, "branch", "--show-current") or None
    changes = changes_at(root)
    dirty = None if changes is None else bool(changes)
    trees = worktrees(root, dirty)
    remote = remote_state(root, branch, head, online)
    pr = pull_request(root, branch, head, online)
    records = {kind: evidence(root / "output" / "evidence" / (kind + ".json"), head)
               for kind in ("tests", "acceptance")}
    try:
        import pr_evidence as pr_evidence_module
        records["pr_evidence"] = pr_evidence_module.evidence_status(
            root / "output" / "evidence" / "pr_evidence.json", head,
        )
    except ImportError:
        records["pr_evidence"] = {"status": "missing"}
    issues = []
    if dirty:
        issues.append("dirty_worktree")
    if len(trees) > 1:
        issues.append("multiple_worktrees")
    if any(tree["dirty"] and not tree["current"] for tree in trees):
        issues.append("dirty_linked_worktree")
    if any(tree["dirty"] is None for tree in trees):
        issues.append("worktree_status_unknown")
    if not branch:
        issues.append("detached_head")
    elif not remote.get("upstream"):
        issues.append("no_upstream")
    if remote["status"] != "synced":
        issues.append("remote_" + remote["status"])
    if pr.get("matches_head") is False:
        issues.append("pr_head_mismatch")
    if pr["status"] == "none" and branch != "main":
        issues.append("no_pr")
    if pr["status"] == "unavailable":
        issues.append("pr_unavailable")
    if any(tree["prunable"] for tree in trees):
        issues.append("prunable_worktree")
    if not any(tree["current"] and tree["commit"] == head and tree["branch"] == branch
               for tree in trees):
        issues.append("worktree_head_mismatch")
    for kind in ("tests", "acceptance"):
        record = records[kind]
        if record["status"] != "current":
            issues.append(kind + "_" + record["status"])
        elif record["result"] != "passed":
            issues.append(kind + "_" + record["result"])
    if git(root, "rev-parse", "--verify", "HEAD") != head:
        raise ValueError("HEAD changed during inspection; repeat the command")
    return {"branch": branch, "commit": head, "dirty": dirty, "changes": changes,
            "worktrees": trees, "remote": remote, "pr": pr, "evidence": records,
            "patch_generation_runs": patch_generation_runs(root),
            "unverified_orchestration": legacy_runs(root), "issues": issues}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--online", action="store_true", help="Query Git and GitHub without fetching")
    parser.add_argument("--write", action="store_true", help="Publish output/project_state.json")
    args = parser.parse_args()
    try:
        root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel"))
        report = json.dumps(inspect(root, args.online), sort_keys=True, separators=(",", ":"))
        if args.write:
            directory = root / "output"
            if directory.is_symlink():
                raise ValueError("output must be a local directory")
            directory.mkdir(exist_ok=True)
            destination = directory / "project_state.json"
            if destination.is_symlink():
                raise ValueError("Refusing to replace a report symlink")
            with NamedTemporaryFile("w", dir=directory, delete=False) as stream:
                stream.write(report + "\n")
            os.replace(stream.name, destination)
        print(report)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        print(f"Inspection failed: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
