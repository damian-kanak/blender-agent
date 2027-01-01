"""Offline regression: recover canonical diff from a real invalid-hunk model response."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from blender_agent.development.model_patch_diagnostics import DEMO_DIAGNOSTICS_FILENAME
from blender_agent.development.model_patch_recovery import (
    PATCH_RECOVERY_REPORT_FILENAME,
    RECOVERED_CANONICAL_PATCH_FILENAME,
    SOURCE_FINGERPRINTS_FILENAME,
    recover_canonical_patch,
    recover_from_review_directory,
)
from blender_agent.development.patch import inspect_unified_diff
from blender_agent.development.specifications import DevelopmentError
from blender_agent.development.wheel_feature_patch import (
    WHEEL_FEATURE_PATCH_ALLOWED_PATHS,
    WHEEL_FEATURE_PATCH_MAX_LOC_DELTA,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _fixture_review_dir(tmp_path: Path) -> Path:
    review = tmp_path / "review"
    review.mkdir()
    shutil.copy(
        FIXTURES / "wheel_feature_patch_model_patch_diagnostics.json",
        review / DEMO_DIAGNOSTICS_FILENAME,
    )
    shutil.copy(
        FIXTURES / "wheel_feature_patch_source_fingerprints.json",
        review / SOURCE_FINGERPRINTS_FILENAME,
    )
    return review


def test_live_failure_patch_fails_inspect_before_recovery():
    diagnostics = json.loads(
        (FIXTURES / "wheel_feature_patch_model_patch_diagnostics.json").read_text(encoding="utf-8"),
    )
    raw = diagnostics["raw_model_response_redacted"]
    assert diagnostics["patch_validation_failure"] == "invalid_patch"
    with pytest.raises(DevelopmentError, match="invalid_patch"):
        inspect_unified_diff(raw, repo_root=REPO_ROOT)


def test_recount_recovery_produces_applicable_canonical_patch(tmp_path: Path):
    diagnostics = json.loads(
        (FIXTURES / "wheel_feature_patch_model_patch_diagnostics.json").read_text(encoding="utf-8"),
    )
    fingerprints = json.loads(
        (FIXTURES / "wheel_feature_patch_source_fingerprints.json").read_text(encoding="utf-8"),
    )
    recovery = recover_canonical_patch(
        diagnostics["raw_model_response_redacted"],
        project_root=REPO_ROOT,
        source_fingerprints=fingerprints,
        allowed_paths=list(WHEEL_FEATURE_PATCH_ALLOWED_PATHS),
        max_loc_delta=WHEEL_FEATURE_PATCH_MAX_LOC_DELTA,
    )
    assert recovery["original_patch_validation_failure"] == "invalid_patch"
    assert recovery["patch_applicable"] is True
    assert recovery["recovered_validation_failure"] is None
    canonical = recovery["recovered_canonical_patch"]
    assert isinstance(canonical, str) and canonical.startswith("diff --git")
    inspect_unified_diff(canonical, repo_root=REPO_ROOT)


def test_recover_from_review_preserves_diagnostics_and_writes_repaired_patch(tmp_path: Path):
    review_dir = _fixture_review_dir(tmp_path)
    original_diag = (review_dir / DEMO_DIAGNOSTICS_FILENAME).read_text(encoding="utf-8")

    report = recover_from_review_directory(
        review_dir,
        project_root=REPO_ROOT,
        allowed_paths=list(WHEEL_FEATURE_PATCH_ALLOWED_PATHS),
        max_loc_delta=WHEEL_FEATURE_PATCH_MAX_LOC_DELTA,
    )

    assert report["patch_applicable"] is True
    assert report["diagnostics_preserved"] is True
    assert (review_dir / DEMO_DIAGNOSTICS_FILENAME).read_text(encoding="utf-8") == original_diag
    assert (review_dir / RECOVERED_CANONICAL_PATCH_FILENAME).is_file()
    assert (review_dir / PATCH_RECOVERY_REPORT_FILENAME).is_file()
    repaired = (review_dir / RECOVERED_CANONICAL_PATCH_FILENAME).read_text(encoding="utf-8")
    assert "full_assembly" in repaired
    raw = json.loads(original_diag)["raw_model_response_redacted"]
    inspect_unified_diff(repaired, repo_root=REPO_ROOT)
    with pytest.raises(DevelopmentError, match="invalid_patch"):
        inspect_unified_diff(raw, repo_root=REPO_ROOT)