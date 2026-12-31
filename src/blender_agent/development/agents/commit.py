"""Commit TaskAgent that records only verified implementer-produced changes."""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from blender_agent.coordination.contracts import AgentExecutionContext, AgentExecutionResult
from blender_agent.development.commit_bindings import resolve_commit_specification
from blender_agent.development.fingerprints import (
    fingerprint_worktree_files,
    fingerprints_match,
    validate_file_fingerprints,
)
from blender_agent.development.patch import checklist_path_for_branch
from blender_agent.development.worktree_continuity import verify_prior_stage_continuity
from blender_agent.development.specifications import DevelopmentError, validate_development_task
from blender_agent.planning.task_graph import TaskSpec

_ACCEPTANCE_PREFIX = "docs/acceptance/"
_IMPLEMENTER_AGENT_ID = "dev-implementer"


class CommitAgent:
    agent_id = "dev-commit"

    def __init__(self, repo_root: Path):
        self._repo_root = repo_root

    def supports(self, task: TaskSpec) -> bool:
        return task.kind == "commit" and task.component == "git"

    async def execute(self, task: TaskSpec, context: AgentExecutionContext) -> AgentExecutionResult:
        validate_development_task(task)
        resolved, resolve_reason, resolve_outputs = resolve_commit_specification(task, context)
        if resolve_reason is not None:
            return _failed(task, resolve_reason, outputs=resolve_outputs)
        assert resolved is not None
        expected_head = resolved.expected_head
        expected_files = list(resolved.expected_files)
        commit_message = resolved.commit_message
        implementer_task_id = resolved.implementer_task_id

        evidence, evidence_reason = _implementer_evidence(
            context,
            implementer_task_id=implementer_task_id,
            expected_head=expected_head,
            expected_files=expected_files,
        )
        if evidence_reason is not None:
            return _failed(task, evidence_reason, outputs=evidence)

        continuity = verify_prior_stage_continuity(
            self._repo_root,
            context,
            implementer_task_id,
            prior_agent_id=_IMPLEMENTER_AGENT_ID,
            head_keys=("head",),
        )
        if continuity is not None:
            reason, outputs = continuity
            return _failed(task, reason, outputs=outputs)

        try:
            branch = _git_branch(self._repo_root)
            head = _git_head(self._repo_root)
        except DevelopmentError as error:
            return _failed(task, str(error))

        if evidence.get("branch") and evidence["branch"] != branch:
            return _failed(
                task,
                "branch_changed",
                outputs={"expected": evidence["branch"], "actual": branch},
            )
        if head != expected_head:
            return _failed(task, "head_changed", outputs={"expected": expected_head, "actual": head})

        try:
            dirty_paths, staged_paths = _changed_paths(self._repo_root)
        except DevelopmentError as error:
            return _failed(task, str(error))

        checklist_path = checklist_path_for_branch(branch)
        protected = {
            path
            for path in dirty_paths | staged_paths | set(expected_files)
            if _is_protected_path(path, checklist_path)
        }
        if protected:
            return _failed(task, "protected_checklist_path", outputs={"paths": sorted(protected)})

        unrelated_staged = sorted(path for path in staged_paths if path not in expected_files)
        if unrelated_staged:
            return _failed(task, "unrelated_staged_changes", outputs={"paths": unrelated_staged})

        unexpected = sorted(path for path in dirty_paths if path not in expected_files)
        if unexpected:
            return _failed(task, "unexpected_files", outputs={"paths": unexpected})

        missing = sorted(path for path in expected_files if path not in dirty_paths)
        if missing:
            return _failed(task, "missing_verified_changes", outputs={"paths": missing})

        mismatch = _fingerprint_mismatch(self._repo_root, expected_files, evidence["file_fingerprints"])
        if mismatch is not None:
            return _failed(task, "content_fingerprint_mismatch", outputs=mismatch)

        try:
            _stage_verified_files(self._repo_root, expected_files)
            staged_after = _staged_paths(self._repo_root)
        except DevelopmentError as error:
            return _failed(task, str(error))

        extra_staged = sorted(path for path in staged_after if path not in expected_files)
        if extra_staged:
            return _failed(task, "unrelated_staged_changes", outputs={"paths": extra_staged})
        if set(staged_after) != set(expected_files):
            return _failed(
                task,
                "staged_files_mismatch",
                outputs={"expected": expected_files, "actual": staged_after},
            )

        mismatch = _fingerprint_mismatch(self._repo_root, expected_files, evidence["file_fingerprints"])
        if mismatch is not None:
            return _failed(task, "content_fingerprint_mismatch", outputs=mismatch)

        try:
            _git_commit(self._repo_root, commit_message)
            new_head = _git_head(self._repo_root)
            committed_files = _commit_files(self._repo_root, new_head)
        except DevelopmentError as error:
            return _failed(task, str(error))

        if new_head == head:
            return _failed(task, "commit_failed")
        if set(committed_files) != set(expected_files):
            return _failed(
                task,
                "committed_files_mismatch",
                outputs={"expected": expected_files, "actual": committed_files, "commit": new_head},
            )

        return AgentExecutionResult(
            task_id=task.task_id,
            status="success",
            agent_id=self.agent_id,
            reason="changes_committed",
            outputs={
                "branch": branch,
                "previous_head": head,
                "commit": new_head,
                "files_committed": list(expected_files),
                "run_id": context.run_id,
                "verification": {
                    "commit_created": True,
                    "verified_files_only": True,
                },
            },
        )


def _implementer_evidence(
    context: AgentExecutionContext,
    *,
    implementer_task_id: str,
    expected_head: str,
    expected_files: list[str],
) -> tuple[dict[str, Any], str | None]:
    result = context.completed.get(implementer_task_id)
    if result is None:
        return {}, "commit_dependency_missing"
    if result.status != "success" or result.agent_id != _IMPLEMENTER_AGENT_ID:
        return {
            "implementer_status": result.status,
            "implementer_agent_id": result.agent_id,
        }, "implementer_not_verified"
    outputs = result.outputs or {}
    verification = outputs.get("verification") or {}
    if verification.get("changes_within_scope") is not True:
        return {"verification": verification}, "implementer_not_verified"
    files_touched = outputs.get("files_touched")
    if not isinstance(files_touched, list) or not files_touched:
        return {"files_touched": files_touched}, "implementer_not_verified"
    try:
        verified_files = [_normalize_repo_path(path) for path in files_touched]
    except DevelopmentError:
        return {"files_touched": files_touched}, "implementer_not_verified"
    if set(verified_files) != set(expected_files):
        return {
            "expected_files": expected_files,
            "files_touched": verified_files,
        }, "implementer_files_mismatch"
    implementer_head = outputs.get("head")
    if implementer_head != expected_head:
        return {
            "expected_head": expected_head,
            "implementer_head": implementer_head,
        }, "implementer_head_mismatch"
    try:
        file_fingerprints = validate_file_fingerprints(verified_files, outputs.get("file_fingerprints"))
    except DevelopmentError as error:
        return {"file_fingerprints": outputs.get("file_fingerprints")}, str(error)
    evidence = {
        "files_touched": verified_files,
        "file_fingerprints": file_fingerprints,
        "head": implementer_head,
        "branch": outputs.get("branch"),
    }
    return evidence, None


def _fingerprint_mismatch(
    repo_root: Path,
    files: list[str],
    expected: dict[str, str],
) -> dict[str, Any] | None:
    try:
        actual = fingerprint_worktree_files(repo_root, files)
    except DevelopmentError as error:
        return {"reason": str(error)}
    if fingerprints_match(expected, actual):
        return None
    changed = sorted(path for path in files if expected.get(path) != actual.get(path))
    return {
        "expected": expected,
        "actual": actual,
        "paths": changed,
    }


def _changed_paths(repo_root: Path) -> tuple[set[str], set[str]]:
    porcelain = _git_output(repo_root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    dirty: set[str] = set()
    staged: set[str] = set()
    records = [record for record in porcelain.split("\0") if record]
    index = 0
    while index < len(records):
        record = records[index]
        if len(record) < 4:
            raise DevelopmentError("git_status_invalid")
        code = record[:2]
        path = record[3:]
        if code[0] in {"R", "C"} or code[1] in {"R", "C"}:
            index += 1
            if index >= len(records):
                raise DevelopmentError("git_status_invalid")
            new_path = records[index]
            for item in (_normalize_repo_path(path), _normalize_repo_path(new_path)):
                dirty.add(item)
                if code[0] not in {" ", "?"}:
                    staged.add(item)
        else:
            normalized = _normalize_repo_path(path)
            dirty.add(normalized)
            if code[0] not in {" ", "?"}:
                staged.add(normalized)
        index += 1
    return dirty, staged


def _staged_paths(repo_root: Path) -> list[str]:
    output = _git_output(repo_root, "diff", "--cached", "--name-only", "-z")
    return [_normalize_repo_path(path) for path in output.split("\0") if path]


def _stage_verified_files(repo_root: Path, files: list[str]) -> None:
    _git_run(repo_root, "add", "--", *files)


def _git_commit(repo_root: Path, message: str) -> None:
    _git_run(repo_root, "commit", "-m", message)


def _commit_files(repo_root: Path, commit: str) -> list[str]:
    output = _git_output(repo_root, "diff-tree", "--no-commit-id", "--name-only", "-r", "-z", commit)
    return [_normalize_repo_path(path) for path in output.split("\0") if path]


def _git_head(repo_root: Path) -> str:
    return _git_output(repo_root, "rev-parse", "HEAD").strip()


def _git_branch(repo_root: Path) -> str:
    branch = _git_output(repo_root, "rev-parse", "--abbrev-ref", "HEAD").strip()
    if not branch or branch == "HEAD":
        raise DevelopmentError("detached_head")
    return branch


def _git_output(repo_root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=repo_root,
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        raise DevelopmentError("git_command_failed")
    return completed.stdout


def _git_run(repo_root: Path, *args: str) -> None:
    completed = subprocess.run(
        ["git", *args],
        cwd=repo_root,
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        raise DevelopmentError("git_command_failed")


def _normalize_repo_path(raw: str) -> str:
    if not isinstance(raw, str) or not raw or raw != raw.strip():
        raise DevelopmentError("unsafe_commit_path")
    if raw.startswith("/") or raw.startswith("\\") or "\\" in raw:
        raise DevelopmentError("unsafe_commit_path")
    if any(ord(char) < 32 for char in raw):
        raise DevelopmentError("unsafe_commit_path")
    parts = Path(raw).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        raise DevelopmentError("unsafe_commit_path")
    if parts[0] == ".git" or raw == ".git":
        raise DevelopmentError("unsafe_commit_path")
    return "/".join(parts)


def _is_protected_path(path: str, checklist_path: str) -> bool:
    return (
        path == "docs/acceptance"
        or path.startswith(_ACCEPTANCE_PREFIX)
        or path == checklist_path
    )


def _failed(
    task: TaskSpec,
    reason: str,
    *,
    outputs: dict[str, Any] | None = None,
) -> AgentExecutionResult:
    return AgentExecutionResult(
        task_id=task.task_id,
        status="failed",
        agent_id=CommitAgent.agent_id,
        reason=reason,
        outputs=outputs or {},
    )
