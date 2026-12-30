# Experiment 15 — Supervised motorcycle tyre correction

Run from the repository root with project dependencies installed. The default
uses deterministic proposals and analytical bounds. It needs no Blender,
credentials, billing database or model request.

```sh
uv run python examples/supervised_demo.py
```

For a real scene with simulated proposals, confirm Blender is ready in a fresh
disposable scene, Object Mode, with MCP connected. Avoid concurrent edits.

```sh
uv run python examples/supervised_demo.py --blender
```

Each Blender edit requires an affirmative `y`. Check the target name, proposed
dimensions and feedback before approving. The first edit adds one new mesh.
Subsequent edits scale only that mesh's object. It remains in the scene on
completion or failure. A lost execution response may mean an edit occurred.
Inspect the scene before rerunning. Each invocation uses a new target.

## Loop and supervision

1. Propose absolute outside diameter and width in metres. The simulated first
   proposal deliberately uses 0.54 m instead of 0.60 m.
2. Validate exactly two JSON numbers. Diameter must be 0.45–0.75 m and width
   0.08–0.16 m. Proposals cannot select targets, change placement or supply
   executable code.
3. In Blender, use a fixed mesh builder and the data API. Before a correction,
   check the run marker, scene, object and mesh session IDs, single-user mesh
   and supported object structure. A missing or replaced target stops the run.
4. Compare scene inventory against the original baseline. Require precisely
   the new tyre mesh and no removals or type changes. Capture fresh targeted
   four-view evidence in Blender. Simulation does not generate images.
5. Use the [geometry inspector](experiment-14a.md) to check world X/Y/Z
   extents of 0.60/0.12/0.60 m and centre (2, 0, 0.30) m within 2 mm.
6. The offline reviewer checks inventory and, for Blender, evidence files.
   Success means deterministic dimensions and inventory passed. Inspect the
   image manually. No automated visual approval, topology check or collision
   test is claimed. Overlapping bounding boxes are review candidates. Repeated
   fixtures at the same coordinates can obscure each other.
7. Feed measured extent errors into the next proposal. Permit at most two
   corrections after creation. Centre drift, invalid proposals, evidence or
   execution errors, refusal and budget denial stop the run without retries.

## Paid mode

Only after explicit authorization, adding `--paid` switches the proposal source
to the production text gateway. The Blender flag remains independent. Before
each request the CLI asks separately for permission. Declining the first
prompt avoids even loading configuration. Only the tyre instruction, numeric
proposal and error feedback enter the prompt. No screenshots are sent.
The production gateway uses configured model rates, the persistent
`data/openai_spending.db` ledger and 90% usable budget. Each request is capped
at 512 output tokens. Reservation estimates cannot guarantee provider billing.
Uncertain provider failures may leave an outstanding reservation. Reconcile it
before retrying. Simulation does not touch the production ledger.

## Reports and tests

The CLI prints the unique path `output/supervised/<run-id>/report.json`.
It records both modes, stop reason, target, each proposal and correction,
measurements, inventory delta, review, relative previews, settled response
costs and, when available, shared ledger totals. A paid response count excludes
requests with no returned usage. A transport failure before setup may leave
only a failure report. Per-attempt snapshots always use the pre-creation scene
as the baseline. Exit 0 means success, 1 means controlled stop and 2 means error.

```sh
uv run pytest -q tests/test_supervised.py tests/test_modelling_agent.py
uv run python tools/development.py test
```

Paid paths are tested with a fake provider and isolated SQLite ledgers.
