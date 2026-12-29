# Experiment 14A — Deterministic geometry inspection

The visual reviewer flagged possible overlap and requested a numerical diameter.
This exercise reads evaluated vertices in world coordinates through Blender MCP.
It is read-only: no Blender operators, changes, saved scene, LLM calls or spending.

## Run

Keep Blender open with MCP connected and the Experiment 12 tyre present in the
active view layer. If the object was lost, rerun the perception demo in a
disposable scene and use the new name.

```sh
uv run pytest -v
uv run python examples/geometry_demo.py --target YOUR_EXISTING_TYRE_NAME
```

The fixture specification comes from Experiment 12: world X/Z extents 0.60 m,
Y thickness 0.12 m, bounds centre (2, 0, 0.30) m. The default tolerance is 2 mm
per coordinate. Unitless scenes assume 1 Blender unit = 1 metre; metric and
imperial scenes use scene scale_length. Compare actual measured bounds with
the specification. Matching extents do not prove a circular tyre or axle
orientation on their own.

The report is saved to output/geometry/geometry_<run-id>.json. It includes
view-layer/frame context, bounds, mesh counts, numeric checks and AABB overlap
candidates. A size/centre mismatch writes the report and returns exit code 1.
An absent or empty target fails rather than creating it.

## Overlap interpretation

Axis-aligned bounding boxes (AABBs) are a fast broad-phase candidate search.
Overlapping boxes do NOT establish surface intersection or interpenetration.
A rim inside a hollow tyre can have overlapping bounds while being valid.
Contact with zero positive overlap is not reported. This scan checks evaluated
mesh vertices in the active view layer/current frame only, excluding non-mesh
geometry and instances; it caps traversal at one million mesh vertices and
fails if exceeded. Empty meshes are listed separately. It does not assess
topology, shape correctness or true collisions. Do not combine the old image
and current geometry as if they were guaranteed to describe the same scene state.

Next: a controller captures fresh evidence and coordinates the modeller,
deterministic inspector and visual reviewer. Keep actual geometry changes
human-approved. A separate narrow-phase collision check can be added later.
