"""Experiment 20B: full five-mesh wheel assembly preview (specification tests)."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from blender_agent.agents import hierarchical_planning, supervised
from blender_agent.blender.front_wheel import BrakeDiscScene, HubScene
from blender_agent.blender.wheel import RimScene, WheelPart
from blender_agent.coordination import wheel_agents, wheel_blender
from blender_agent.coordination.wheel_blender import (
    MESH_CAPTURE_KEYS,
    capture_wheel_blender_evidence,
    mesh_capture_targets,
    run_coordinated_wheel_assembly,
)


def expected_full_assembly_mesh_targets(state) -> list[str]:
    """Spec helper: ordered five mesh Blender names (independent of production API)."""
    by_key = dict(mesh_capture_targets(state))
    return [by_key[key] for key in MESH_CAPTURE_KEYS]
def png_header():
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xdb\x00\x00\x00\x00IEND\xaeB`\x82"


def _monkeypatch_successful_blender_measure(monkeypatch):
    good = {
        "spec_matches": True,
        "center_checks": {axis: {"passed": True, "error_m": 0} for axis in "XYZ"},
        "extent_checks": {axis: {"error_m": 0} for axis in "XYZ"},
    }

    async def apply(self, dimensions):
        self.dimensions = dimensions

    async def measure(self):
        return good

    for cls in (WheelPart, RimScene, HubScene, BrakeDiscScene):
        monkeypatch.setattr(cls, "apply", apply)
        monkeypatch.setattr(cls, "measure", measure)

    async def inventory(self):
        state = dict(self.simulated_inventory)
        if self.dimensions is not None:
            state[self.target] = "MESH"
        return state

    for cls in (WheelPart, RimScene, HubScene, BrakeDiscScene):
        monkeypatch.setattr(cls, "inventory", inventory)

    monkeypatch.setattr(
        hierarchical_planning,
        "assembly_points",
        AsyncMock(side_effect=lambda parts: [part.simulated_points() for part in parts]),
    )


def _monkeypatch_capture(monkeypatch):
    async def capture(_session, names, folder):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "angles_0.png"
        path.write_bytes(png_header())
        (folder / "caption.txt").write_text(
            f"targeted capture for {','.join(names)}",
            encoding="utf-8",
        )
        return [path]

    monkeypatch.setattr(hierarchical_planning, "capture_target", capture)
    monkeypatch.setattr(supervised, "capture_target", capture)
    monkeypatch.setattr(wheel_agents, "capture_target", capture)
    monkeypatch.setattr(wheel_blender, "capture_target", capture)


def _wheel_state(run_dir):
    state = SimpleNamespace(
        parts={},
        run_dir=run_dir,
    )
    for key in MESH_CAPTURE_KEYS:
        state.parts[key] = SimpleNamespace(target=f"wheel::{key}")
    return state


def test_mesh_capture_targets_lists_all_five_meshes(tmp_path):
    targets = dict(mesh_capture_targets(_wheel_state(tmp_path)))
    assert set(targets) == set(MESH_CAPTURE_KEYS)
    assert len(targets) == 5


def test_capture_wheel_blender_evidence_writes_full_assembly_folder(tmp_path, monkeypatch):
    async def capture(_session, names, folder):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "angles_0.png"
        path.write_bytes(png_header())
        (folder / "caption.txt").write_text(
            f"targeted capture for {','.join(names)}",
            encoding="utf-8",
        )
        return [path]

    monkeypatch.setattr(
        "blender_agent.coordination.wheel_blender.capture_target",
        capture,
    )
    session = AsyncMock()
    state = _wheel_state(tmp_path / "run")
    captures = asyncio.run(capture_wheel_blender_evidence(session, state, state.run_dir))

    full_dir = state.run_dir / "captures" / "full_assembly"
    assert full_dir.is_dir(), "expected captures/full_assembly/ on disk"
    assert (full_dir / "angles_0.png").is_file()
    assert captures["full_assembly"] is not None
    assert captures["full_assembly"]["targets"] == expected_full_assembly_mesh_targets(state)


def test_capture_wheel_blender_evidence_keeps_tyres_and_rim_assembly(tmp_path, monkeypatch):
    async def capture(_session, names, folder):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "angles_0.png"
        path.write_bytes(png_header())
        return [path]

    monkeypatch.setattr(
        "blender_agent.coordination.wheel_blender.capture_target",
        capture,
    )
    session = AsyncMock()
    state = _wheel_state(tmp_path / "run")
    captures = asyncio.run(capture_wheel_blender_evidence(session, state, state.run_dir))

    assembly = captures.get("assembly")
    assert assembly is not None
    assert set(assembly["targets"]) == {"wheel::tyre", "wheel::rim"}
    assert (state.run_dir / "captures" / "assembly" / "angles_0.png").is_file()


def test_coordinated_blender_report_includes_full_assembly_capture(tmp_path, monkeypatch):
    session = AsyncMock()
    _monkeypatch_successful_blender_measure(monkeypatch)
    _monkeypatch_capture(monkeypatch)

    _, state, document = asyncio.run(run_coordinated_wheel_assembly(
        tmp_path / "full-assembly",
        run_id="20b-spec",
        session=session,
        scene_id=11,
        approve=lambda _q: True,
    ))

    assert document["status"] == "success"
    full = document["captures"].get("full_assembly")
    assert full is not None, "coordination report must include captures.full_assembly"
    assert full["targets"] == expected_full_assembly_mesh_targets(state)
    preview = tmp_path / "full-assembly" / "captures" / "full_assembly" / "angles_0.png"
    assert preview.is_file()