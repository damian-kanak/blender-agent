# Experiment 21A — Project observability (patch generation runs)

## Goal

Expose patch-generation run visibility in `tools/project_state.py` via
`patch_generation_runs`: run IDs, preparation status, failure and cost summaries,
artifact paths, and independent preparation/diagnostics/recovery records.

Scope is inspector JSON only (21A.1). No recovery execution, paid API calls, or
raw model response bodies in output.

## Verification

The tested full SHA is the branch HEAD recorded in `output/evidence/tests.json`
and `output/evidence/acceptance.json` when `development.py finish` succeeds.
Implementation for observability landed in `442470a` and `56177af`; later commits
on this branch add documentation and close-out notes only.

### Automated (agent-recorded)

- `uv run pytest -q tests/test_project_state.py` — 20 passed (includes legacy
  `_review_root` regression with sanitized fixtures).
- `uv run python tools/development.py test` — 486 passed; evidence in
  `output/evidence/tests.json` at the SHA above.
- Acceptance criteria recorded in `output/evidence/acceptance.json` at the same
  SHA (keys match `docs/acceptance/experiment-21a-project-observability.json`).

### Manual integration (owner-reported; agent cross-check)

The owner manually ran the project state inspector against **local Experiment 20B
artifacts** under gitignored `output/feature_patch_review/` (legacy layout without
`preparation.status`). They confirmed:

- `_review_root` `record_status`: `partial`
- `records.diagnostics.failure_reason`: `invalid_patch`
- `records.recovery.outcome`: `recovered`
- Top-level / preparation settled cost: `unknown` (not zero)
- `provenance`: `legacy_review_root_artifacts_not_assumed_same_request`

On the closing agent run, `python tools/development.py status --online` on the same
checkout reproduced the same `_review_root` shape in `patch_generation_runs`
(independently observed inspector output, not a replay of the owner's session).
No paid calls or recovery tools were run for this check.

### Reported vs verified

| Check | Who performed |
| --- | --- |
| Pytest / regression | Agent at tested SHA |
| Named acceptance criteria | Agent against tests + inspector behaviour |
| Real 20B artifact layout | Owner manual integration; structure confirmed by agent `status` on this machine |

## Limitations

- Only runs under `output/feature_patch_review/` are listed; other patch pipelines
  are out of scope for 21A.1.
- Legacy `_review_root` does not assert that co-located files belong to one request.
- `pr_unavailable` on some workers without `gh` auth does not block local `finish`
  planning when PR exists and is readable online.