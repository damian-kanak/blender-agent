"""Regression checks for acceptance observation commit binding."""
import pytest

from blender_agent.development.acceptance_observations import (
    acceptance_observations,
    validate_acceptance_observations,
)

HEAD = "a" * 40
CRITERIA = ["one", "two"]


def test_stale_observation_commit_is_rejected():
    payload = acceptance_observations(
        commit="b" * 40,
        criteria={"one": True, "two": True},
    )
    record, reason = validate_acceptance_observations(CRITERIA, HEAD, payload)
    assert record is None
    assert reason == "observations_stale"


def test_valid_observations_match_head():
    payload = acceptance_observations(commit=HEAD, criteria={"one": True, "two": True})
    record, reason = validate_acceptance_observations(CRITERIA, HEAD, payload)
    assert reason is None
    assert record == {"one": True, "two": True}


@pytest.mark.parametrize("payload", [
    {},
    {"commit": HEAD},
    {"criteria": {"one": True, "two": True}},
    {"commit": "short", "criteria": {"one": True, "two": True}},
])
def test_malformed_observations_are_invalid(payload):
    record, reason = validate_acceptance_observations(CRITERIA, HEAD, payload)
    assert record is None
    assert reason in {"observations_invalid", "acceptance_criteria_incomplete"}