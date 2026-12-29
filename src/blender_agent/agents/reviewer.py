"""Experiment 13A: a review contract and a deterministic, offline reviewer."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from blender_agent.blender.observation import scene_delta


@dataclass(frozen=True)
class ReviewRequest:
    instruction: str
    target: str
    delta: dict[str, list[str]]
    target_type: str | None
    images: tuple[Path, ...]


@dataclass(frozen=True)
class ReviewReport:
    verdict: Literal["rejected", "needs_visual_review"]
    inventory_passed: bool
    visual_status: Literal["not_assessed"]
    findings: tuple[str, ...]
    requested_checks: tuple[str, ...]


class ReviewProvider(Protocol):
    async def review(self, request: ReviewRequest) -> ReviewReport:
        ...


def _inventory(path: Path) -> dict[str, str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not all(
        isinstance(name, str) and isinstance(kind, str)
        for name, kind in data.items()
    ):
        raise ValueError(f"Invalid name/type inventory: {path}")
    return data


def _has_image_header(path: Path) -> bool:
    """Basic file sanity check, not image decoding or visual assessment."""
    with path.open("rb") as file:
        header = file.read(12)
    if path.suffix == ".png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if path.suffix == ".jpg":
        return header.startswith(b"\xff\xd8\xff")
    if path.suffix == ".webp":
        return header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    return False


def load_review_request(
    run_dir: Path, target: str, instruction: str
) -> ReviewRequest:
    """Read a completed Experiment 12 run; do not contact Blender or an LLM."""
    if not target.strip() or not instruction.strip():
        raise ValueError("Target and instruction are required")

    before = _inventory(run_dir / "before.json")
    after = _inventory(run_dir / "after.json")
    delta = scene_delta(before, after)
    recorded_delta = json.loads((run_dir / "delta.json").read_text(encoding="utf-8"))
    if recorded_delta != delta:
        raise ValueError("Recorded delta does not match the scene snapshots")

    caption = (run_dir / "caption.txt").read_text(encoding="utf-8")
    if "plain viewport" in caption.lower():
        raise ValueError("Preview was a viewport fallback")

    images = tuple(sorted(
        path for path in run_dir.glob("angles_*")
        if path.is_file() and path.suffix in {".png", ".jpg", ".webp"}
    ))
    if not images or not all(_has_image_header(path) for path in images):
        raise ValueError("Missing or invalid preview image headers")

    return ReviewRequest(
        instruction=instruction,
        target=target,
        delta=delta,
        target_type=after.get(target),
        images=images,
    )


class MockReviewProvider:
    """Check inventory only. Never pretend to interpret an image."""

    async def review(self, request: ReviewRequest) -> ReviewReport:
        findings = []
        if request.delta["added"] != [request.target]:
            findings.append("Expected exactly one new object matching the target.")
        if request.delta["removed"]:
            findings.append("Existing objects disappeared.")
        if request.delta["type_changed"]:
            findings.append("Existing object types changed.")
        if request.target_type != "MESH":
            findings.append("Target is not a mesh.")

        passed = not findings
        return ReviewReport(
            verdict="needs_visual_review" if passed else "rejected",
            inventory_passed=passed,
            visual_status="not_assessed",
            findings=tuple(findings) or (
                "Inventory matches the expected single mesh addition.",
            ),
            requested_checks=(
                "Check tyre shape and orientation in all four views.",
                "Check dimensions using Blender geometry measurements.",
            ) if passed else (),
        )


class ReviewerAgent:
    def __init__(self, provider: ReviewProvider):
        self.provider = provider

    async def review_run(
        self, run_dir: Path, target: str, instruction: str
    ) -> ReviewReport:
        request = load_review_request(run_dir, target, instruction)
        return await self.provider.review(request)
