# Experiment 13B — Budget-protected multimodal review

The visual reviewer consumes the single PNG angle sheet from Experiment 12.
It first checks the deterministic inventory, then generates a structured visual
opinion. No Blender modifications occur. Do not treat the opinion as measured
geometry or final approval.

## Run locally

```sh
uv run pytest -v
uv run python examples/visual_review_demo.py output/perception/YOUR_RUN_ID --target YOUR_OBJECT_NAME
```

Default mode is offline: a fake provider returns a clearly labelled uncertain
report, and a temporary ledger records simulated usage. No actual API spend.

Only after reviewing the code and dry-run, append `--live` to the same command.
The CLI requires explicit confirmation; it sends the angle sheet and prompt to
OpenAI, uses the real persistent spending database and 90% usable budget from
.env, defaults to Standard processing, and makes one request with no retries.
Do not use sensitive scenes.

## Budget profile

GPT-5.4 mini, high detail: standard rates $0.75/$4.50 per million input/output
tokens, documented maximum 2,500 image patches x 1.2; reserve 3,001 image tokens
including rounding. The fixture is restricted to one PNG, <=1100 px each side,
<=4 MiB. Text allowance uses UTF-8 byte count, schema bytes and framing margin.
The output cap is 1,200 tokens; add a 20% monetary cushion. A $0.02 per-review
reservation ceiling and the shared ledger gate both apply. Incomplete output
with usage is settled; unknown usage retains the reservation. Overruns are
recorded and raised rather than silently retried.

Prices and preprocessing checked on 2026-12-29:
- https://developers.openai.com/api/docs/models/gpt-5.4-mini
- https://developers.openai.com/api/docs/guides/images-vision
- https://developers.openai.com/api/docs/guides/structured-outputs

These are conservative local estimates, not a guaranteed provider-side hard cap.
Cached billing discounts, taxes, account-specific premiums and future pricing
changes are not reconciled by this ledger. Review pricing before real calls.
A network failure may leave a reservation that must be reconciled manually.
The existing text gateway is untouched: VisionGateway shares its ledger,
but has its own explicit model/pricing profile.

The mock and SDK payload tests require no paid model. Live API compatibility
and visual response quality are to be tested locally, after explicit consent.
