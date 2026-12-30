# Experiment 17 — Live wheel assembly proposals

From the repository root, run the deterministic comparison. The default needs
no Blender connection, credentials or model calls.

```sh
uv run python examples/live_wheel_demo.py
```

The run rebuilds the [Experiment 16](experiment-16.md) wheel in simulation,
records proposal metrics and checks them against the deterministic baseline:
undersized first proposals, one correction per component, accepted
600/120 mm tyre and 360/90 mm rim, complete fit checks, zero paid requests.

## Live model proposals

Paid modelling stays opt-in. Only after explicit authorization:

```sh
uv run python examples/live_wheel_demo.py --paid
```

`--paid` still uses the production text gateway, configured model rates, the
persistent `data/openai_spending.db` ledger and 90% usable budget. Each
component proposal, including corrections, asks separately for permission.
Declining the first prompt avoids loading configuration. After approval, and
before the first billed request, the run verifies:

- configured model name
- positive input and output token prices
- configured budget and remaining usable allowance
- shared ledger spent and reserved totals

A missing price, empty ledger remainder or later reservation denial stops the
run. Images stay local. No model-supplied Python is executed.

Blender remains independent of paid modelling. Confirm a disposable scene
before using `--blender`. The live or simulated candidate then runs in
`Wheel17_<run prefix>` after the offline baseline.

```sh
uv run python examples/live_wheel_demo.py --blender
```

## Metrics and comparison

The consolidated report at `output/live_wheel/<run-id>/report.json` includes
the Experiment 16 baseline metrics, candidate metrics and their comparison.
Measured values are input and output tokens, settled request cost, modelling
time, total execution time and correction counts for tyre and rim. Proposal
deltas record whether the first and accepted dimensions match the baseline.

The candidate keeps Experiment 16 ownership, numeric validation, at most two
corrections per component and the seven wheel fit checks. The run stops on
budget denial, approval refusal, invalid response, unrecoverable failure or
bounded correction completion.

## Tests and limitations

```sh
uv run pytest -q tests/test_live_wheel.py tests/test_assembly.py tests/test_supervised.py
uv run python tools/development.py test
```

Paid paths are tested with a fake provider and isolated SQLite ledgers. A
successful comparison does not certify arbitrary model quality, physical
mounting or visual approval. Live billed proposals require separate human
approval and are outside the default offline verification.
