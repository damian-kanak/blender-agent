"""Persist local model patch diagnostics without leaking credentials."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

_GITHUB_TOKEN = re.compile(r"ghp_[A-Za-z0-9]{20,}")
_OPENAI_KEY = re.compile(r"sk-[A-Za-z0-9]{20,}")
_PEM_PRIVATE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")

DEMO_DIAGNOSTICS_FILENAME = "model_patch_diagnostics.json"


def redact_sensitive_text(text: str) -> str:
    redacted = _PEM_PRIVATE.sub("[REDACTED_PRIVATE_KEY]", text)
    redacted = _GITHUB_TOKEN.sub("[REDACTED_GITHUB_TOKEN]", redacted)
    redacted = _OPENAI_KEY.sub("[REDACTED_OPENAI_KEY]", redacted)
    return redacted


def write_model_patch_diagnostics(
    path: Path,
    *,
    raw_model_response: str,
    validation_failure: str,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "patch_validation_failure": validation_failure,
        "raw_model_response_redacted": redact_sensitive_text(raw_model_response),
        "raw_model_response_bytes": len(raw_model_response.encode("utf-8")),
    }
    if input_tokens is not None:
        payload["input_tokens"] = input_tokens
    if output_tokens is not None:
        payload["output_tokens"] = output_tokens
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return payload