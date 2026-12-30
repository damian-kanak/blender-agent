# Experiment 16 — Two-component motorcycle wheel

From the repository root, run the deterministic planner and geometry simulation.

```sh
uv run python examples/assembly_demo.py
```

The default run needs no Blender connection, credentials or model calls. It
builds two separate indexed profiles in memory for the fit checks. Both
simulated proposals start undersized so the correction path is exercised.

## Component contract

| Component | Outer diameter | Opening | Width along Y | First proposal |
| --- | ---: | ---: | ---: | ---: |
| Tyre | 600 mm | 360 mm | 120 mm | 540 mm diameter |
| Annular rim | 360 mm | 320 mm | 90 mm | 340 mm diameter |

Both meshes are upright in X/Z with their axle along world Y and centre at
(2, 0, 0.30) metres. The tyre has a circular 60 mm section radius on a
240 mm major radius. The cylindrical rim has a 20 mm radial wall. Its outer
surface meets the tyre's inner equator, with 15 mm of tyre width beyond each
rim side. These simplified profiles omit bead seats, flanges, spokes and hub.

## Supervision and ownership

Each component uses the [Experiment 15 loop](experiment-15.md) with its own
target, owner token, scene/object/mesh identity, numeric proposal limits and
at most two corrections. Scaling preserves the opening-to-outer-diameter
ratio. The rim starts only after tyre acceptance. Its baseline must contain
just the accepted tyre. A changed inventory, ownership failure, declined
edit, exhausted budget or failed component stops assembly. There is no
automatic repair of the other component.

For integration confirm Blender MCP is running with a single Blender window
in Object Mode. Avoid concurrent edits or scene switches.

```sh
uv run python examples/assembly_demo.py --blender
```

This creates a fresh empty scene named `Wheel16_<run prefix>`. Check each
proposal and enter `y` to approve that edit. The CLI switches back to the
prior scene on exit and leaves the disposable scene available for inspection.
If communication or restoration fails, inspect the window before retrying.
No scene is automatically deleted.

Paid modelling is independent of Blender. Only after explicit authorization,
`--paid` asks for approval before each text request. Both components use the
same production gateway configuration, persistent spending ledger and 90%
usable budget. No model-supplied Python is executed. Images stay local.

## Verification and report

The component loop checks bounds and placement within 2 mm. Assembly then
remeasures both evaluated Blender meshes together in world metres. The
offline equivalent uses the scaled profile samples. All seven checks must pass.

- Recheck both bounding boxes and all cross-section radii and axial offsets
  (1 mm profile tolerance), including the tyre opening and rim bore.
- Compare both measured axle directions with Y and each other within 0.5°.
- Require radial centre offset and axial centre offset each at most 1 mm.
- Compare both rim edges with the tyre seat in X/Z at all 48 corresponding
  angular sections. Maximum mismatch is 1 mm. Require nonnegative side
  margin after accounting for the axial offset.

These are checks of the fixed profiles in their generated angular order.
They do not certify arbitrary mesh topology, physical mounting, load capacity
or collision clearance. Overlapping axis-aligned boxes are expected for
concentric components. Inspect the four-view captures manually.

The CLI prints the path to `output/assembly/<run-id>/report.json`. It includes
the component reports, correction attempts, dimensions, fit checks, previews,
settled response costs and stop reason. Each component also has its own
directory. A transport failure after report generation is recorded separately
in `transport_failure.json`. Exit 0 means success, 1 means a controlled stop or
failed fit and 2 means an operational failure.

Run `uv run pytest -q tests/test_assembly.py tests/test_supervised.py` for
focused coverage and `uv run python tools/development.py test` on a clean
commit for full regression evidence.
