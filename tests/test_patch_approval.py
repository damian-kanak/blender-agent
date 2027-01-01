"""Patch approval prompt (Experiment 20A A5.2)."""
from __future__ import annotations

import io

from blender_agent.development.patch_approval import format_patch_approval_prompt, read_patch_approval
from blender_agent.development.patch_provider import _APPROVE_QUESTION


def test_provider_question_does_not_duplicate_authorize_line():
    question = _APPROVE_QUESTION.format(
        available="0.09",
        estimate="0.002",
        input_tokens=256,
        max_output=4096,
    )
    text = format_patch_approval_prompt(question)
    assert text.count("Authorize one billed text request for patch generation") == 1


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