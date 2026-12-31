"""Read-only access to Development Orchestrator inspector JSON."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any


def fetch_development_status(repo_root: Path, *, online: bool = False) -> dict[str, Any]:
    command = [sys.executable, "tools/development.py", "status"]
    if online:
        command.append("--online")
    completed = subprocess.run(
        command,
        cwd=repo_root,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"development_status_failed:{completed.returncode}:{completed.stdout.strip()[:200]}",
        )
    return json.loads(completed.stdout)