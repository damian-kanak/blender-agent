"""Validate modelling-experiment PR evidence for development finish."""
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


def verify_geometry(root, record):
    geometry = record.get("geometry_verification")
    require(isinstance(geometry, dict), "geometry_verification_missing")
    require(geometry.get("assembly_passed") is True, "geometry_assembly_not_passed")
    components = geometry.get("components")
    require(isinstance(components, dict) and components, "geometry_components_missing")
    for kind, payload in components.items():
        require(isinstance(kind, str) and kind.strip(), "geometry_components_invalid")
        require(isinstance(payload, dict) and payload.get("spec_matches") is True,
                f"geometry_{kind}_not_verified")
    report_path = record.get("artifact_report")
    if report_path:
        path = root / report_path
        require(path.is_file(), "artifact_report_missing")
        report = json.loads(path.read_text(encoding="utf-8"))
        require(report.get("assembly", {}).get("passed") is True, "artifact_report_geometry_mismatch")
        for kind in components:
            component = (report.get("components") or {}).get(kind) or {}
            attempt = (component.get("attempts") or [{}])[0]
            measured = (attempt.get("geometry") or {}).get("spec_matches")
            require(measured is True, f"artifact_geometry_{kind}_mismatch")


def verify_api_usage(record):
    usage = record.get("api_usage")
    require(isinstance(usage, dict), "api_usage_missing")
    for field in ("text_requests", "vision_requests", "elapsed_seconds"):
        require(isinstance(usage.get(field), (int, float)) and usage[field] >= 0,
                f"api_usage_{field}_invalid")
    for field in ("text_settled_usd", "vision_settled_usd", "total_settled_usd"):
        _positive_decimal(usage.get(field), field)
    limitations = record.get("known_limitations")
    require(isinstance(limitations, list) and limitations
            and all(isinstance(item, str) and item.strip() for item in limitations),
            "known_limitations_missing")


def verify_embedded_images(record, pr_body):
    images = record.get("embedded_images")
    require(isinstance(images, list) and images, "embedded_images_missing")
    urls = []
    for item in images:
        if isinstance(item, str):
            url = item
        elif isinstance(item, dict):
            url = item.get("url")
        else:
            url = None
        require(isinstance(url, str) and IMAGE_URL.match(url), "embedded_images_invalid")
        urls.append(url)
    if pr_body is None:
        return urls
    markdown_urls = IMAGE_MARKDOWN.findall(pr_body)
    require(markdown_urls, "pr_description_missing_images")
    for url in urls:
        require(url in pr_body, "pr_description_missing_embedded_url")
    return urls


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


def verify_modelling_pr_evidence(root, head, branch, checklist, pr):
    if not is_modelling_experiment(branch, checklist):
        return None
    path = root / "output/evidence/pr_evidence.json"
    record = load_pr_evidence(path, head)
    verify_geometry(root, record)
    verify_api_usage(record)
    body = fetch_pr_body(root, pr["number"]) if pr.get("number") else None
    verify_embedded_images(record, body)
    require(record.get("pr_number") == pr.get("number"), "pr_evidence_pr_number_mismatch")
    return {"embedded_images": len(record.get("embedded_images", [])),
            "artifact_report": record.get("artifact_report")}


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