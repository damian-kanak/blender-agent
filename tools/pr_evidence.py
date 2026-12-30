"""Validate and prepare modelling-experiment PR evidence for development finish."""
import json
import re
import subprocess
from decimal import Decimal, InvalidOperation
from pathlib import Path

IMAGE_MARKDOWN = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")
IMAGE_URL = re.compile(
    r"^https://raw\.githubusercontent\.com/[^/]+/[^/]+/[0-9a-f]{7,40}/.+\.(?:png|webp|jpg|jpeg|gif)$",
    re.I,
)


class EvidenceError(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise EvidenceError(reason)


def is_modelling_experiment(branch, checklist):
    if checklist.get("modelling_experiment") is False:
        return False
    if checklist.get("modelling_experiment") is True:
        return True
    return branch.startswith("experiment-")


def _positive_decimal(value, name):
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, TypeError, AttributeError) as error:
        raise EvidenceError(f"invalid_{name}") from error
    if not number.is_finite() or number < 0:
        raise EvidenceError(f"invalid_{name}")
    return number


def _decimal_equal(left, right):
    return _positive_decimal(left, "value") == _positive_decimal(right, "value")


def accepting_attempt(component):
    attempts = component.get("attempts") or []
    require(attempts, "component_attempts_missing")
    accepting = [
        attempt for attempt in attempts
        if (attempt.get("geometry") or {}).get("spec_matches") is True
        or attempt.get("decision") == "accept_dimensions"
    ]
    require(accepting, "no_accepting_geometry_attempt")
    return accepting[-1]


def geometry_summary_from_report(report):
    components = report.get("components") or {}
    require(components, "artifact_components_missing")
    summary = {"components": {}, "assembly_passed": None}
    assembly = report.get("assembly")
    if isinstance(assembly, dict) and "passed" in assembly:
        summary["assembly_passed"] = bool(assembly.get("passed"))
    for kind, component in components.items():
        attempt = accepting_attempt(component)
        geometry = attempt.get("geometry") or {}
        require(geometry.get("spec_matches") is True, f"final_geometry_{kind}_not_verified")
        summary["components"][kind] = {
            "spec_matches": True,
            "attempt_index": attempt.get("index"),
            "corrections_applied": component.get("corrections_applied", 0),
        }
    if summary["assembly_passed"] is None:
        require(len(components) == 1, "single_component_or_assembly_required")
    else:
        require(summary["assembly_passed"] is True, "geometry_assembly_not_passed")
    return summary


def api_usage_from_report(report):
    text_cost = report.get("text_settled_cost_usd", report.get("settled_cost_usd", "0"))
    vision_cost = report.get("vision_settled_cost_usd", report.get("vision_cost_usd", "0"))
    return {
        "text_requests": int(report.get("paid_responses", 0)),
        "vision_requests": int(report.get("vision_responses", 0)),
        "text_settled_usd": str(_positive_decimal(text_cost, "text_settled_usd")),
        "vision_settled_usd": str(_positive_decimal(vision_cost, "vision_settled_usd")),
        "total_settled_usd": str(
            _positive_decimal(text_cost, "text_settled_usd")
            + _positive_decimal(vision_cost, "vision_settled_usd")
        ),
        "elapsed_seconds": float(report.get("elapsed_seconds", 0)),
        "modelling_seconds": float(report.get("modelling_seconds", 0)),
    }


def resolve_preview_path(root, report_path, kind, preview):
    run_dir = report_path.parent
    for candidate in (run_dir / preview, run_dir / kind / preview):
        if candidate.is_file():
            resolved = candidate.resolve()
            require(str(resolved).startswith(str(root.resolve())), "artifact_image_outside_repo")
            return resolved
    raise EvidenceError("artifact_image_missing")


def discover_image_artifacts(root, report_path, report):
    run_dir = report_path.parent
    run_rel = report_path.parent.relative_to(root)
    images = []
    assembly_png = run_dir / "angles_0.png"
    if assembly_png.is_file():
        images.append({
            "label": "assembly",
            "artifact_path": str(run_rel / "angles_0.png"),
        })
    for kind, component in (report.get("components") or {}).items():
        attempt = accepting_attempt(component)
        for preview in attempt.get("previews") or []:
            path = resolve_preview_path(root, report_path, kind, preview)
            images.append({
                "label": kind,
                "artifact_path": str(path.relative_to(root)),
            })
    require(images, "embedded_images_missing")
    return images


def attach_publish_urls(images, publish_map):
    out = []
    for item in images:
        path = item["artifact_path"]
        url = publish_map.get(path) if publish_map else None
        entry = dict(item)
        if url:
            require(isinstance(url, str) and IMAGE_URL.match(url), "embedded_images_invalid")
            entry["url"] = url
        out.append(entry)
    return out


def load_pr_evidence(path, head):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise EvidenceError("pr_evidence_missing") from None
    except (OSError, json.JSONDecodeError, TypeError) as error:
        raise EvidenceError("pr_evidence_invalid") from error
    require(isinstance(data, dict), "pr_evidence_invalid")
    require(data.get("commit") == head, "pr_evidence_stale")
    require(data.get("result") == "passed", "pr_evidence_failed")
    return data


def verify_geometry(root, record, report):
    geometry = record.get("geometry_verification")
    require(isinstance(geometry, dict), "geometry_verification_missing")
    expected = geometry_summary_from_report(report)
    if expected["assembly_passed"] is not None:
        require(geometry.get("assembly_passed") is True, "geometry_assembly_not_passed")
    recorded = geometry.get("components") or {}
    require(set(recorded) == set(expected["components"]), "geometry_components_mismatch")
    for kind, payload in expected["components"].items():
        row = recorded.get(kind) or {}
        require(row.get("spec_matches") is True, f"geometry_{kind}_not_verified")
        require(row.get("attempt_index") == payload["attempt_index"],
                f"geometry_{kind}_wrong_accepting_attempt")
        require(row.get("corrections_applied") == payload["corrections_applied"],
                f"geometry_{kind}_correction_mismatch")


def verify_api_usage(record, report):
    usage = record.get("api_usage")
    require(isinstance(usage, dict), "api_usage_missing")
    expected = api_usage_from_report(report)
    for field in ("text_requests", "vision_requests"):
        require(usage.get(field) == expected[field], f"api_usage_{field}_mismatch")
    for field in ("text_settled_usd", "vision_settled_usd", "total_settled_usd"):
        require(_decimal_equal(usage.get(field), expected[field]), f"api_usage_{field}_mismatch")
    require(float(usage.get("elapsed_seconds")) == expected["elapsed_seconds"],
            "api_usage_elapsed_seconds_mismatch")
    limitations = record.get("known_limitations")
    require(isinstance(limitations, list) and limitations
            and all(isinstance(item, str) and item.strip() for item in limitations),
            "known_limitations_missing")


def verify_embedded_images(root, record, pr_body, report_path):
    images = record.get("embedded_images")
    require(isinstance(images, list) and images, "embedded_images_missing")
    urls = []
    for item in images:
        require(isinstance(item, dict), "embedded_images_invalid")
        artifact_path = item.get("artifact_path")
        url = item.get("url")
        require(isinstance(artifact_path, str), "embedded_images_invalid")
        path = root / artifact_path
        require(path.is_file(), "artifact_image_missing")
        run_root = report_path.parent.resolve()
        require(str(path.resolve()).startswith(str(run_root)), "artifact_image_outside_run")
        require(isinstance(url, str) and IMAGE_URL.match(url), "embedded_images_invalid")
        urls.append(url)
    if pr_body is None:
        return urls
    require(IMAGE_MARKDOWN.findall(pr_body), "pr_description_missing_images")
    for url in urls:
        require(url in pr_body, "pr_description_missing_embedded_url")
    return urls


def load_artifact_report(root, record):
    report_path = record.get("artifact_report")
    require(isinstance(report_path, str) and report_path.strip(), "artifact_report_missing")
    path = root / report_path
    require(path.is_file(), "artifact_report_missing")
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise EvidenceError("artifact_report_invalid") from error
    require(isinstance(report, dict), "artifact_report_invalid")
    require(report.get("status") == "success", "artifact_report_not_successful")
    return path, report


def fetch_pr_body(root, number):
    try:
        raw = subprocess.check_output(
            ["gh", "pr", "view", str(number), "--json", "body"],
            cwd=root, text=True, stderr=subprocess.DEVNULL,
        )
        body = json.loads(raw).get("body")
        require(isinstance(body, str), "pr_body_unavailable")
        return body
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError, EvidenceError):
        raise EvidenceError("pr_body_unavailable") from None


def prepare_from_report(root, head, pr_number, artifact_report, limitations, publish_map=None):
    path = root / artifact_report
    require(path.is_file(), "artifact_report_missing")
    report = json.loads(path.read_text(encoding="utf-8"))
    geometry = geometry_summary_from_report(report)
    images = attach_publish_urls(discover_image_artifacts(root, path, report), publish_map)
    require(all("url" in item for item in images), "publish_urls_incomplete")
    record = {
        "commit": head,
        "result": "passed",
        "pr_number": pr_number,
        "artifact_report": artifact_report.replace("\\", "/"),
        "embedded_images": images,
        "geometry_verification": geometry,
        "api_usage": api_usage_from_report(report),
        "known_limitations": list(limitations),
    }
    return record, render_pr_description(record)


def render_pr_description(record):
    lines = ["## Modelling experiment evidence", ""]
    usage = record["api_usage"]
    lines.append(
        f"- **API:** {usage['text_requests']} text + {usage['vision_requests']} vision requests; "
        f"**${usage['total_settled_usd']}** total ({usage['elapsed_seconds']}s elapsed)"
    )
    geometry = record["geometry_verification"]
    if geometry.get("assembly_passed") is not None:
        lines.append(f"- **Assembly fit:** passed")
    for kind, payload in geometry["components"].items():
        lines.append(
            f"- **{kind}:** accepted on attempt {payload['attempt_index']} "
            f"({payload['corrections_applied']} correction(s))"
        )
    lines.append("")
    for image in record["embedded_images"]:
        label = image.get("label", "capture")
        lines.append(f"### {label}")
        lines.append(f"![{label}]({image['url']})")
        lines.append("")
    lines.append("## Known limitations")
    for item in record["known_limitations"]:
        lines.append(f"- {item}")
    lines.append("")
    return "\n".join(lines)


def write_prepared_evidence(root, record, description):
    directory = root / "output" / "evidence"
    directory.mkdir(parents=True, exist_ok=True)
    evidence_path = directory / "pr_evidence.json"
    evidence_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    snippet_path = directory / "pr_description_snippet.md"
    snippet_path.write_text(description, encoding="utf-8")
    return evidence_path, snippet_path


def verify_modelling_pr_evidence(root, head, branch, checklist, pr):
    if not is_modelling_experiment(branch, checklist):
        return None
    path = root / "output" / "evidence" / "pr_evidence.json"
    record = load_pr_evidence(path, head)
    report_path, report = load_artifact_report(root, record)
    verify_geometry(root, record, report)
    verify_api_usage(record, report)
    body = fetch_pr_body(root, pr["number"]) if pr.get("number") else None
    verify_embedded_images(root, record, body, report_path)
    require(record.get("pr_number") == pr.get("number"), "pr_evidence_pr_number_mismatch")
    return {
        "embedded_images": len(record.get("embedded_images", [])),
        "artifact_report": record.get("artifact_report"),
        "components": list(record["geometry_verification"]["components"]),
    }


def evidence_status(path, head):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        commit = data.get("commit")
        result = data["result"]
        if result not in ("passed", "failed", "pending"):
            raise ValueError
        if commit is None:
            return {"status": "unverified", "result": result}
        if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", commit):
            raise ValueError
        return {"status": "current" if commit == head else "stale",
                "commit": commit, "result": result}
    except FileNotFoundError:
        return {"status": "missing"}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {"status": "invalid"}