# Experiment 14B — bounded single-command orchestration

## Goal
Compose Experiments 12, 13A and 14A in one MCP session, without copying target names, invoking an LLM or starting a correction loop.

## Run
In a disposable Blender scene, switch to Object Mode and start the MCP add-on server.
From the repository root:

```bash
uv run python examples/orchestration_demo.py --fixture
```

The flag explicitly authorises one new tyre mesh. Repeated runs add new objects at the same position; use a fresh disposable scene to avoid overlap. No objects are automatically deleted. Do not edit or switch scenes during the run.

## Acceptance
- Preflight inventory succeeds before mutation.
- Exactly one new mesh appears; no names disappear or object types change.
- World extents X/Y/Z are 0.60/0.12/0.60 m, centred at (2, 0, 0.30) m, within 2 mm.
- Fresh target-specific four-angle sheet (no accepted plain-viewport fallback).
- Offline reviewer returns needs_visual_review, not an invented visual pass.
- Unique output/orchestration/<run-id>/ contains snapshots, delta, geometry, preview, caption and consolidated report.json.
- Zero paid model calls, no retry or cleanup.
- Errors stop later stages; the report records the failing stage and partial evidence when the workflow is able to write it.

Exit codes: 0 = deterministic gates passed, visual review pending; 1 = rejected; 2 = operational failure.

AABB overlap candidates are not proven collisions. Inventory checks do not prove existing mesh data or transforms are unchanged. No visual interpretation, mesh intersection test or autonomous repair is included. MCP connection/initialisation failure can occur before a run directory is created. A failed mutation call can leave a fixture in the scene.

## Verification
```bash
uv run pytest -q
```
Then run the live Blender fixture command above. Inspect report.json and the angle sheet before merging.
