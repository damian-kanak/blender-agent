import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from pr_evidence import (
    EvidenceError,
    accepting_attempt,
    api_usage_from_report,
    geometry_summary_from_report,
    is_modelling_experiment,
    prepare_from_report,
    verify_api_usage,
    verify_embedded_images,
    verify_geometry,
)


URL = "https://raw.githubusercontent.com/acme/repo/abcdef1/docs/a.png"


def test_modelling_branch_detection():
    assert is_modelling_experiment("experiment-18-live", {}) is True
    assert is_modelling_experiment("feature/foo", {"modelling_experiment": False}) is False
    assert is_modelling_experiment("feature/foo", {"modelling_experiment": True}) is True
    assert is_modelling_experiment("feature/foo", {}) is False


def test_accepting_attempt_uses_final_corrected_geometry():
    component = {
        "corrections_applied": 1,
        "attempts": [
            {"index": 0, "geometry": {"spec_matches": False}},
            {"index": 1, "geometry": {"spec_matches": True}, "decision": "accept_dimensions"},
        ],
    }
    assert accepting_attempt(component)["index"] == 1


def test_single_component_geometry_without_assembly(tmp_path):
    report = {
        "status": "success",
        "paid_responses": 1,
        "vision_responses": 0,
        "text_settled_cost_usd": "0.01",
        "vision_settled_cost_usd": "0",
        "settled_cost_usd": "0.01",
        "elapsed_seconds": 2.0,
        "modelling_seconds": 1.0,
        "components": {
            "tyre": {
                "corrections_applied": 0,
                "attempts": [{
                    "index": 0,
                    "geometry": {"spec_matches": True},
                    "decision": "accept_dimensions",
                    "previews": ["attempt_0/angles_0.png"],
                }],
            },
        },
    }
    summary = geometry_summary_from_report(report)
    assert summary["assembly_passed"] is None
    assert summary["components"]["tyre"]["attempt_index"] == 0


def _write_run(root, rel, report, images):
    run = root / rel
    run.mkdir(parents=True)
    (run / "report.json").write_text(json.dumps(report))
    for path in images:
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"\x89PNG\r\n\x1a\n")


def test_prepare_and_verify_wheel_report(tmp_path):
    rel = Path("output/multimodal/demo")
    report = {
        "status": "success",
        "paid_responses": 2,
        "vision_responses": 2,
        "text_settled_cost_usd": "0.0001",
        "vision_settled_cost_usd": "0.005",
        "elapsed_seconds": 12.5,
        "modelling_seconds": 3.0,
        "assembly": {"passed": True},
        "components": {
            "tyre": {
                "corrections_applied": 1,
                "attempts": [
                    {
                        "index": 0,
                        "geometry": {"spec_matches": False},
                        "previews": ["attempt_0/angles_0.png"],
                    },
                    {
                        "index": 1,
                        "geometry": {"spec_matches": True},
                        "decision": "accept_dimensions",
                        "previews": ["attempt_1/angles_0.png"],
                    },
                ],
            },
            "rim": {
                "corrections_applied": 0,
                "attempts": [{
                    "index": 0,
                    "geometry": {"spec_matches": True},
                    "decision": "accept_dimensions",
                    "previews": ["attempt_0/angles_0.png"],
                }],
            },
        },
    }
    images = [
        rel / "tyre" / "attempt_1" / "angles_0.png",
        rel / "rim" / "attempt_0" / "angles_0.png",
        rel / "angles_0.png",
    ]
    _write_run(tmp_path, rel, report, images)
    publish = {
        str(rel / "angles_0.png"): URL,
        str(rel / "tyre" / "attempt_1" / "angles_0.png"): URL.replace("a.png", "tyre.png"),
        str(rel / "rim" / "attempt_0" / "angles_0.png"): URL.replace("a.png", "rim.png"),
    }
    record, body = prepare_from_report(
        tmp_path, "abc" * 14, 9, str(rel / "report.json"),
        ["Simulated correction verified offline."],
        publish,
    )
    path = tmp_path / rel / "report.json"
    verify_geometry(tmp_path, record, report)
    verify_api_usage(record, report)
    verify_embedded_images(tmp_path, record, body, path)
    assert "12.5" in body or "12.5" in str(record["api_usage"]["elapsed_seconds"])


def test_geometry_rejects_when_no_accepting_attempt():
    report = {
        "status": "success",
        "components": {
            "tyre": {
                "attempts": [
                    {"index": 0, "geometry": {"spec_matches": False}},
                    {"index": 1, "geometry": {"spec_matches": False}},
                ],
            },
        },
    }
    with pytest.raises(EvidenceError, match="no_accepting_geometry_attempt"):
        geometry_summary_from_report(report)


def test_embedded_image_missing_file(tmp_path):
    rel = Path("output/multimodal/demo")
    report = {
        "status": "success",
        "paid_responses": 0,
        "vision_responses": 0,
        "text_settled_cost_usd": "0",
        "vision_settled_cost_usd": "0",
        "elapsed_seconds": 1.0,
        "modelling_seconds": 0.0,
        "components": {
            "tyre": {
                "attempts": [{
                    "index": 0,
                    "geometry": {"spec_matches": True},
                    "previews": ["attempt_0/angles_0.png"],
                }],
            },
        },
    }
    run = tmp_path / rel
    run.mkdir(parents=True)
    (run / "report.json").write_text(json.dumps(report))
    record = {
        "embedded_images": [{
            "label": "tyre",
            "artifact_path": "output/multimodal/demo/tyre/attempt_0/angles_0.png",
            "url": URL,
        }],
    }
    with pytest.raises(EvidenceError, match="artifact_image_missing"):
        verify_embedded_images(tmp_path, record, None, run / "report.json")


def test_api_usage_mismatch_detected():
    report = {
        "status": "success",
        "paid_responses": 2,
        "vision_responses": 0,
        "text_settled_cost_usd": "0.10",
        "vision_settled_cost_usd": "0",
        "elapsed_seconds": 1.0,
        "modelling_seconds": 0.5,
        "components": {
            "tyre": {"attempts": [{"index": 0, "geometry": {"spec_matches": True}}]},
        },
    }
    record = {"api_usage": api_usage_from_report(report)}
    record["api_usage"]["text_requests"] = 99
    with pytest.raises(EvidenceError, match="api_usage_text_requests_mismatch"):
        verify_api_usage(record, report)