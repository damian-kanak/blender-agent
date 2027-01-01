"""Human approval prompt for billed model patch generation."""
from __future__ import annotations

import sys
from collections.abc import Callable
from typing import TextIO

_APPROVAL_SUFFIX = "Authorize one billed text request for patch generation? [y/N]: "


def format_patch_approval_prompt(question: str) -> str:
    return f"{question.rstrip()}\n{_APPROVAL_SUFFIX}"


def read_patch_approval(
    question: str,
    *,
    input_readline: Callable[[], str] | None = None,
    stderr: TextIO | None = None,
) -> bool:
    """Print the full approval question (including [y/N]) on stderr and flush before reading."""
    stream = stderr if stderr is not None else sys.stderr
    reader = input_readline if input_readline is not None else input
    print(format_patch_approval_prompt(question), file=stream, end="", flush=True)
    return reader().strip().lower() == "y"