"""Patch approval prompt (Experiment 20A A5.2)."""
from __future__ import annotations

import io

from blender_agent.development.patch_approval import format_patch_approval_prompt, read_patch_approval


def test_format_includes_y_n_suffix():
    text = format_patch_approval_prompt("Budget $1.00")
    assert "Budget $1.00" in text
    assert text.endswith("Authorize one billed text request for patch generation? [y/N]: ")


def test_read_patch_approval_prints_complete_prompt_to_stderr():
    stderr = io.StringIO()
    inputs = iter(["y"])
    approved = read_patch_approval(
        "Estimated cost $0.01",
        input_readline=lambda: next(inputs),
        stderr=stderr,
    )
    assert approved is True
    assert "[y/N]" in stderr.getvalue()
    assert "Estimated cost $0.01" in stderr.getvalue()