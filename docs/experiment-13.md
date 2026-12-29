# Experiment 13A — Reviewer handoff (offline)

## Objective

Separate the actor that creates geometry from the role that evaluates evidence.
Start with deterministic inventory checks. The reviewer receives a typed request
containing the instruction, expected target, scene delta, target type, and paths
to the visual evidence. It produces a structured report.

```
Experiment 12 artifacts -> ReviewRequest -> ReviewerAgent -> MockReviewProvider
                                                  |
                                                  v
                                             ReviewReport
```

No new Blender operation, API request, billing ledger entry or API key is needed.
The production modeller and its budget controls are unchanged.

## Run

From the repository root:

```sh
uv run pytest -v
uv run python examples/reviewer_demo.py output/perception/YOUR_RUN_ID --target YOUR_OBJECT_NAME
```

Replace both uppercase placeholders with the actual Experiment 12 run directory
and object name recorded in its delta.json. Reuse an existing completed run.

Expected: inventory_passed true, verdict needs_visual_review, visual_status
not_assessed, and LLM calls zero. A unique review JSON is saved in the run directory.
If the inventory violates the one-new-mesh contract, the script writes a rejected
report and exits with code 1. Invalid evidence raises an error before review.

## What this does not establish

The file header check is not image decoding or visual interpretation. Passing
inventory checks cannot prove dimensions, orientation, materials, mesh quality,
or that pre-existing geometry was untouched. The mock does not approve geometry.
This is a separate offline review, not yet a live agent-to-agent modelling loop.

## Next: Experiment 13B

Add a multimodal model provider with a production report contract, actual image
input and validated structured output. Extend the existing ModelGateway's budget
reservation with conservative image-token estimation and verified model pricing
BEFORE enabling any paid reviewer calls. Both roles must share the persistent
spending ledger for real requests. Test with a fake provider first.
