"""C4.1a smoke demo: apply a predefined patch in a disposable Git repository."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from blender_agent.development.patch import apply_predefined_patch
from blender_agent.development.specifications import DevelopmentError

BRANCH = "experiment-19c-implementer-smoke"
CHECKLIST = f"docs/acceptance/{BRANCH}.json"


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def write_repo(root: Path) -> None:
    env_backup = {
        key: os.environ.get(key)
        for key in (
            "GIT_AUTHOR_NAME",
            "GIT_AUTHOR_EMAIL",
            "GIT_COMMITTER_NAME",
            "GIT_COMMITTER_EMAIL",
            "GIT_CONFIG_GLOBAL",
        )
    }
    os.environ["GIT_AUTHOR_NAME"] = "Smoke"
    os.environ["GIT_AUTHOR_EMAIL"] = "smoke@example.org"
    os.environ["GIT_COMMITTER_NAME"] = "Smoke"
    os.environ["GIT_COMMITTER_EMAIL"] = "smoke@example.org"
    os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
    try:
        root.mkdir()
        git(root, "init", "-b", BRANCH)
        (root / "src").mkdir()
        (root / "src" / "app.py").write_text("print('hello')\n", encoding="utf-8")
        (root / "app.py").write_text("print('root')\n", encoding="utf-8")
        checklist = root / CHECKLIST
        checklist.parent.mkdir(parents=True)
        checklist.write_text('{"criteria":["smoke"]}\n', encoding="utf-8")
        git(root, "add", ".")
        git(root, "commit", "-m", "fixture")
    finally:
        for key, value in env_backup.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def safe_patch() -> str:
    return (
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1 +1 @@\n"
        "-print('hello')\n"
        "+print('world')\n"
    )


def misleading_patch() -> str:
    return (
        "--- src/app.py\n"
        "+++ src/app.py\n"
        "@@ -1 +1 @@\n"
        "-print('hello')\n"
        "+print('world')\n"
    )


def checklist_patch() -> str:
    return (
        f"diff --git a/{CHECKLIST} b/{CHECKLIST}\n"
        f"--- a/{CHECKLIST}\n"
        f"+++ b/{CHECKLIST}\n"
        "@@ -1 +1 @@\n"
        '-{"criteria":["smoke"]}\n'
        '+{"criteria":["changed"]}\n'
    )


def expect_reject(root: Path, patch: str, reason: str, allowed_paths: list[str]) -> None:
    before = git(root, "status", "--porcelain")
    head = git(root, "rev-parse", "HEAD")
    try:
        apply_predefined_patch(
            root,
            patch,
            allowed_paths=allowed_paths,
            max_loc_delta=20,
            protected_paths=[CHECKLIST],
        )
    except DevelopmentError as error:
        if str(error) != reason:
            raise SystemExit(f"expected {reason}, got {error}") from error
    else:
        raise SystemExit(f"expected rejection:{reason}")
    if git(root, "status", "--porcelain") != before:
        raise SystemExit("rejected patch mutated the disposable repository")
    if git(root, "rev-parse", "HEAD") != head:
        raise SystemExit("rejected patch changed HEAD")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="implementer-smoke-") as tmp:
        root = Path(tmp) / "repo"
        write_repo(root)
        head = git(root, "rev-parse", "HEAD")
        inspection = apply_predefined_patch(
            root,
            safe_patch(),
            allowed_paths=["src/"],
            max_loc_delta=20,
            protected_paths=[CHECKLIST],
        )
        if (root / "src" / "app.py").read_text(encoding="utf-8") != "print('world')\n":
            raise SystemExit("safe patch did not update src/app.py")
        if git(root, "rev-parse", "HEAD") != head:
            raise SystemExit("implementer smoke committed in the disposable repository")
        git(root, "checkout", "--", "src/app.py")

        expect_reject(root, misleading_patch(), "path_outside_scope", ["src/"])
        expect_reject(root, checklist_patch(), "protected_checklist_path", ["src/", "docs/"])

        report = {
            "status": "ok",
            "branch": BRANCH,
            "head": head,
            "files_touched": list(inspection.files),
            "diff_stat": {
                "insertions": inspection.insertions,
                "deletions": inspection.deletions,
                "loc_delta": inspection.loc_delta,
            },
            "rejected": ["misleading_prefix_stripped_path", "protected_checklist_path"],
            "committed": False,
        }
        print(json.dumps(report, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
