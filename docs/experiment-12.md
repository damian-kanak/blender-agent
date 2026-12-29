# Experiment 12 — Perception and state verification

This isolated experiment makes no LLM calls and does not use the spending ledger.
It adds one simple tyre to a disposable Blender scene after confirmation. It does not
delete anything. Save any ongoing Blender work and open a new general scene first.

From the repository root:

```sh
uv run pytest -v
uv run python examples/perception_demo.py
```

Keep Blender open and the MCP add-on connected. Review the confirmation and enter y.
The script reads the scene inventory, creates a known torus, reads the inventory again,
checks the difference and requests four solid-shaded views explicitly targeting
the new mesh. It rejects the server's plain-viewport fallback.

Each run has a separate output/perception/<run-id>/ directory:
- before.json and after.json: object names and types
- delta.json: added, removed and type-changed object names
- angles_0.png (or supported equivalent): returned image, normally one tiled sheet
- caption.txt: Blender MCP's description of the image

Check that the delta contains one new PerceptionTyre_... mesh, no removed or type-changed
objects, and that the angle sheet shows the tyre. Existing geometry may be visible nearby.

Limitations: a name/type inventory cannot detect a rename versus deletion/addition,
changes to transforms or mesh topology, and cannot certify visual correctness.
The preview is not an AI review. This experiment does not change the production
modeller and does not roll back Blender changes on failure. Do not use it in a
valuable active scene. The MCP server is currently launched with uvx as in the
existing project, so the locally installed version may affect behavior.
