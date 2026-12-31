"""Structured acceptance observations bound to a verified commit SHA."""
from __future__ import annotations

import re
from typing import Any

_SHA = re.compile(r"^[0-9a-f]{40}$")


def acceptance_observations(*, commit: str, criteria: dict[str, bool]) -> dict[str, Any]:
    """Build an observation payload for RecordAcceptanceAgent providers."""
    return {"commit": commit, "criteria": dict(criteria)}


def validate_acceptance_observations(
    criteria_names: list[str],
    head: str,
    observed: Any,
) -> tuple[dict[str, bool] | None, str | None]:
    if not isinstance(observed, dict):
        return None, "observations_invalid"
    commit = observed.get("commit")
    criteria = observed.get("criteria")
    if not isinstance(commit, str) or _SHA.fullmatch(commit) is None:
        return None, "observations_invalid"
    if commit != head:
        return None, "observations_stale"
    if not isinstance(criteria, dict):
        return None, "acceptance_criteria_incomplete"
    expected = frozenset(criteria_names)
    actual = frozenset(criteria)
    if actual != expected:
        return None, "acceptance_criteria_incomplete"
    for name in criteria_names:
        value = criteria[name]
        if type(value) is not bool:
            return None, "acceptance_criteria_incomplete"
        if not value:
            return None, "acceptance_verification_failed"
    return {name: criteria[name] for name in criteria_names}, None