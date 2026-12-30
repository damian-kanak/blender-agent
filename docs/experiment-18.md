# Experiment 18 — Live multimodal feedback loop

From the repository root, run the multimodal wheel assembly comparison. The
default needs no Blender connection, credentials or model calls.

```sh
uv run python examples/multimodal_feedback_demo.py
```

The offline run reuses [Experiment 16](experiment-16.md) wheel assembly with a
controlled undersized first proposal per component. Each attempt records
deterministic inventory review, geometry inspector measurements and a
simulated visual opinion. Visual findings never replace verified geometry.
At most two corrections per component apply before the run stops.

## Blender and paid paths

Confirm a disposable Blender scene before using `--blender`. Proposals execute
in `Wheel18_<run prefix>`, capture fresh four-view angle sheets, then run
inventory review plus either simulated or live visual review.

```sh
uv run python examples/multimodal_feedback_demo.py --blender
```

Text proposals stay opt-in with `--paid` and reuse the Experiment 17 pricing
preflight, bounded experiment estimate, per-request budget quotes and shared
production ledger. Visual review stays opt-in with `--live-vision`, uses the
Experiment 13B vision profile, quotes each review before approval and shares the
same ledger only in live mode. Offline and Blender simulated vision never write
to the production ledger.

Print the bounded live estimate without billing. For the capped live experiment
(four text and four vision requests, one correction per component):

```sh
uv run python examples/multimodal_feedback_demo.py --estimate --limited
```

The full worst-case ceiling (six text and six vision requests) remains available
with `--estimate --paid --blender --live-vision`. Offline and simulated Blender
runs record `visual_status: simulated`; live vision records `assessed`.

Each attempt records `visual_assessment_mode` (`geometry_simulation`,
`provider_simulation`, or `live_model`) plus separate `text_settled_cost_usd`
and `vision_settled_cost_usd` totals in the consolidated report.

A declined estimate or review, invalid response, exhausted budget, or failed
fit check stops the run with a consolidated report. No model-supplied Python
is executed.

## Report

The consolidated JSON at `output/multimodal/<run-id>/report.json` lists both
components, each attempt’s multimodal findings, assembly fit checks, text and
vision spending, correction counts and stop reason. Geometry acceptance uses
inspector measurements only. Visual verdicts are recorded separately for human
review.

## Tests and limitations

```sh
uv run pytest -q tests/test_multimodal_feedback.py tests/test_assembly.py tests/test_supervised.py
uv run python tools/development.py test
```

Paid paths are tested with fake providers and isolated SQLite ledgers. Visual
approval does not certify dimensions, physical fit or rendering quality. Live
Blender and billed requests require explicit human authorization.