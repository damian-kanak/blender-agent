"""Path hardening for model patch recovery manifests."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from blender_agent.development.model_patch_diagnostics import DEMO_DIAGNOSTICS_FILENAME
from blender_agent.development.model_patch_recovery import (
    SOURCE_FINGERPRINTS_FILENAME,
    load_source_fingerprints,
    recover_canonical_patch,
)
from blender_agent.development.specifications import DevelopmentError
from blender_agent.development.wheel_feature_patch import (
    WHEEL_FEATURE_PATCH_ALLOWED_PATHS,
    WHEEL_FEATURE_PATCH_MAX_LOC_DELTA,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
ALLOWED = list(WHEEL_FEATURE_PATCH_ALLOWED_PATHS)
WHEEL_PATH = ALLOWED[0]


def _base_fingerprints(**overrides: object) -> dict[str, object]:
    payload = json.loads(
        (FIXTURES / "wheel_feature_patch_source_fingerprints.json").read_text(encoding="utf-8"),
    )
    payload.update(overrides)
    return payload


@pytest.mark.parametrize(
    ("manifest_path", "expected"),
    [
        ("/etc/passwd", "unsafe_patch_path"),
        (r"src\blender_agent\coordination\wheel_blender.py", "unsafe_patch_path"),
        ("src/../src/blender_agent/coordination/wheel_blender.py", "unsafe_patch_path"),
        ("src/blender_agent/cli.py", "path_outside_scope"),
        ("docs/acceptance/experiment-20b-first-real-feature.json", "protected_checklist_path"),
    ],
)
def test_manifest_rejects_unsafe_paths_before_read(manifest_path: str, expected: str):
    fingerprints = _base_fingerprints(
        files=[{"path": manifest_path, "fingerprint": "0" * 64}],
    )
    diagnostics = json.loads(
        (FIXTURES / "wheel_feature_patch_model_patch_diagnostics.json").read_text(encoding="utf-8"),
    )
    with pytest.raises(DevelopmentError, match=expected):
        recover_canonical_patch(
            diagnostics["raw_model_response_redacted"],
            project_root=REPO_ROOT,
            source_fingerprints=fingerprints,
            allowed_paths=ALLOWED,
            max_loc_delta=WHEEL_FEATURE_PATCH_MAX_LOC_DELTA,
        )


def test_load_source_fingerprints_validates_manifest(tmp_path: Path):
    review = tmp_path / "review"
    review.mkdir()
    escaped = {"files": [{"path": "../../README.md", "fingerprint": "0" * 64}]}
    (review / SOURCE_FINGERPRINTS_FILENAME).write_text(json.dumps(escaped), encoding="utf-8")
    with pytest.raises(DevelopmentError, match="unsafe_patch_path"):
        load_source_fingerprints(
            review,
            project_root=REPO_ROOT,
            allowed_paths=ALLOWED,
        )


def test_manifest_rejects_symlink_traversal(tmp_path: Path):
    project = tmp_path / "project"
    target = tmp_path / "outside"
    target.mkdir()
    shutil.copy(REPO_ROOT / WHEEL_PATH, target / "wheel_blender.py")
    link = project / WHEEL_PATH
    link.parent.mkdir(parents=True)
    link.symlink_to(target / "wheel_blender.py")

    fingerprints = _base_fingerprints()
    diagnostics = json.loads(
        (FIXTURES / "wheel_feature_patch_model_patch_diagnostics.json").read_text(encoding="utf-8"),
    )
    with pytest.raises(DevelopmentError, match="symlink_path"):
        recover_canonical_patch(
            diagnostics["raw_model_response_redacted"],
            project_root=project,
            source_fingerprints=fingerprints,
            allowed_paths=ALLOWED,
            max_loc_delta=WHEEL_FEATURE_PATCH_MAX_LOC_DELTA,
        )


def test_recover_from_review_still_writes_only_fixed_artifact_names(tmp_path: Path):
    from blender_agent.development.model_patch_recovery import recover_from_review_directory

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
    report = recover_from_review_directory(
        review,
        project_root=REPO_ROOT,
        allowed_paths=ALLOWED,
        max_loc_delta=WHEEL_FEATURE_PATCH_MAX_LOC_DELTA,
    )
    assert report["patch_applicable"] is True
    names = {path.name for path in review.iterdir()}
    assert "recovered_canonical.patch" in names
    assert "patch_recovery.json" in names