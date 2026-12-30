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

`--paid` still uses the production text gateway, the persistent
`data/openai_spending.db` ledger and 90% usable budget. Before any billed
request the run verifies configured model pricing against the official
Standard short-context rates at
https://developers.openai.com/api/docs/pricing. It then reports the remaining
usable budget and the estimated maximum cost of the bounded experiment: at
most six requests, each capped at 512 output tokens. The gateway uses those
verified rates. Each later proposal, including corrections, shows the
remaining budget and estimated request cost before asking separately for
permission.

Print the estimate without making a paid request:

```sh
uv run python examples/live_wheel_demo.py --estimate
```

A missing price, unofficial rate, empty ledger remainder, insufficient budget
for the estimate, declined estimate, or later reservation denial stops the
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
mounting or visual approval. Live billed proposals require approval of the
printed estimate and of each request. They are outside the default offline
verification.
