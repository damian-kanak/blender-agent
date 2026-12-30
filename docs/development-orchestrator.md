# Development Orchestrator

Use Python 3.11+ and Git in a checkout with a commit. The examples assume the
project's Python environment is active. The test command needs pytest and the
project dependencies. Live PR information uses the [Project State Inspector](project-state.md)
and authenticated GitHub CLI. No editor, Blender session or model credentials
are needed. Run these commands separately at the relevant stages.

```sh
python tools/development.py status
python tools/development.py status --online
python tools/development.py start experiment-15-example
python tools/development.py test
python tools/development.py finish
python tools/development.py abandon
```

Each call prints one compact JSON object with `operation`, `status`, fresh
`before` and `after` inspector snapshots and any `details` or blocking `reason`.
Inspection is repeated even after a refusal or failed command. An unavailable
snapshot is null. Exit 0 means `ok` or `awaiting_approval`, 1 means `blocked`
or a failed test suite, and 2 means an operational or argument error.
Inspect the final state after errors. A successful fast-forward can remain
if a later branch switch fails. The tool never rolls back user work.

## Ownership and first commit

The lead coding agent owns implementation, testing, verification and PR
handoff. The human owner performs the final merge. Neither a successful
`finish` nor PR approval delegates the merge to an agent.

After `start`, **before writing implementation or tests**, define all acceptance
criteria in the path returned as `details.checklist`. The same rule applies to
feature branches. Use the complete branch name under `docs/acceptance/`, so
`feature/example` uses `docs/acceptance/feature/example.json`. For the example
branch above, create `docs/acceptance/experiment-15-example.json` with this shape.

```json
{"criteria":["target identified","capture verified"]}
```

Use unique nonempty strings without surrounding whitespace. Commit only that
file in the first commit after branching from main. Then implement the work.

```sh
git add -- docs/acceptance/experiment-15-example.json
git commit -m "Define experiment acceptance criteria" -- docs/acceptance/experiment-15-example.json
```

`finish` uses Git ancestry relative to live origin/main. It requires one
unambiguous first branch commit containing only the checklist, followed by
implementation. Late, mixed, missing or subsequently changed checklists block
readiness, even if a later commit restores the original file. This verifies
commit order. Git cannot prove when someone began editing locally. If an
existing branch predates the rule, report that limitation to the owner.
Do not rewrite history to manufacture an earlier checklist.

## Safety checks

Use `status` anytime. It reads local refs by default. Add `--online` to query
the remote and PR. Other operations require one clean, accessible checkout on
a branch, consistent HEAD metadata and no unfinished Git operation. Untracked
files count. Resolve discrepancies yourself before retrying. A shared directory
lock under Git's common directory prevents overlapping orchestrator operations.
If interrupted, check for an active process before handling a stale
`development-orchestrator.lock`. The lock cannot prevent independent Git clients
or other clones from acting. Avoid concurrent edits.

- **start** runs from main. It checks the requested name against local and live
  origin branches, fetches origin/main and allows only a fast-forward of main.
  It creates a local branch in the same checkout. Names use `experiment-` and
  lowercase alphanumeric words separated by hyphens. Numbered experiments
  share an ID across descriptions, so `experiment-15-a` conflicts with
  `experiment-15-b`. IDs 15A and 15B are distinct. Other names match by full
  slug after stripping feature/ and experiment- prefixes. Existing branches
  are preserved. No automatic push or worktree creation.
- **test** runs the current interpreter's `-m pytest -q` locally. It can run before
  publication. It atomically replaces ignored `output/evidence/tests.json` with
  a pending record first, then records passed or failed for the original SHA
  only if the branch and commit still match and the checkout remains clean.
  An interrupted or inconsistent run can leave pending evidence. Test failures
  include the exit code and pytest summary. Run pytest directly for full logs.
- **finish** checks live origin, an open non-draft PR targeting main at the
  same SHA, no requested changes, no competing branch, and a branch containing
  the current origin/main plus at least one commit. Both evidence records must
  pass for HEAD. Missing live PR information blocks readiness. The report records
  the PR number, base, commit, checklist commit and verified criteria for
  handoff to the human owner.
- **abandon** prepares a preservation checklist with branch, commit, remote
  backup status and available PR number. It rejects main, merged PRs and
  mismatched PR heads. An unsynced or unavailable backup needs independent
  verification. A plan alone does not authorize closure.

Neither command merges a PR, closes it, resets files or deletes branches.
An abandoned experiment may be deleted separately only after explicit human
approval identifying the branch, commit and scope. Recheck if HEAD changes.
A closed PR or abandonment plan does not release the ID. Once all matching
local branches and live origin branches have been removed, `start` permits
the ID again. There is no permanent reservation. Use a new checklist commit
and new evidence for the replacement.

## Modelling experiment PR evidence

Branches whose name starts with `experiment-`, or whose checklist sets
`"modelling_experiment": true`, must publish `output/evidence/pr_evidence.json`
at the tested commit before `finish` succeeds. Feature and other non-modelling
branches may set `"modelling_experiment": false` to skip visual requirements.

`finish` already requires current `tests.json` and `acceptance.json`. For
modelling experiments it also checks `pr_evidence.json` and, via the GitHub CLI,
that the open PR description embeds every recorded image URL (typically
`raw.githubusercontent.com/.../*.png`).

Record geometry verification, API usage, elapsed time and known limitations
from existing local run artifacts such as `output/multimodal/<run-id>/report.json`.
Do not make new paid API requests to produce this file.

Use **`prepare-pr-evidence`** to generate `output/evidence/pr_evidence.json` and
`output/evidence/pr_description_snippet.md` from a consolidated run report:

```bash
python tools/development.py prepare-pr-evidence \
  --report output/multimodal/<run-id>/report.json \
  --pr <number> \
  --limitation "Simulated correction verified offline." \
  --publish output/multimodal/<run-id>/angles_0.png=https://raw.githubusercontent.com/.../assembly.png
```

Repeat `--publish` for every embedded image (`artifact_path=published raw URL`).
`finish` cross-checks the record against `artifact_report`, requires PNG files
under the run directory (final accepted attempt previews plus assembly when present),
and checks the open PR body embeds each published URL.

Geometry uses the **final accepting attempt** per component (after corrections).
Single-component runs may omit `assembly.passed`; multi-component runs require
`assembly.passed: true`.

```json
{
  "commit": "<full tested SHA>",
  "result": "passed",
  "pr_number": 11,
  "artifact_report": "output/multimodal/<run-id>/report.json",
  "embedded_images": [{
    "label": "tyre",
    "artifact_path": "output/multimodal/<run-id>/tyre/attempt_1/angles_0.png",
    "url": "https://raw.githubusercontent.com/.../tyre.png"
  }],
  "geometry_verification": {
    "assembly_passed": true,
    "components": {
      "tyre": {"spec_matches": true, "attempt_index": 1, "corrections_applied": 1},
      "rim": {"spec_matches": true, "attempt_index": 0, "corrections_applied": 0}
    }
  },
  "api_usage": {
    "text_requests": 2,
    "vision_requests": 2,
    "text_settled_usd": "0.0001705",
    "vision_settled_usd": "0.00584400",
    "total_settled_usd": "0.00601450",
    "elapsed_seconds": 13.9
  },
  "known_limitations": ["Controlled correction exercised offline; live model may accept on first attempt."]
}
```

`finish` blocks when PR evidence is missing, stale, failed, inconsistent with
the artifact report, or when required images are not embedded in the PR body.

## Acceptance evidence

The lead agent verifies the complete committed checklist using observed test,
reviewer or CI results. Record them in ignored `output/evidence/acceptance.json`.
Replace the placeholder with the full SHA tested. Record failures honestly.

```json
{"commit":"<full tested SHA>","result":"passed","criteria":{"target identified":true,"capture verified":true}}
```

The evidence keys must match the predefined names exactly, regardless of
order. Missing, extra or duplicate keys, a failed overall result, or any value
other than JSON `true` block finish. The inspector can still display a summary
without named checks. That alone cannot satisfy finish. The agent remains
responsible for actually performing or verifying each check.

## Regression tests

Run `python -m pytest -q tests/test_development.py` for the CLI tests. They use
temporary repositories, local bare remotes, simulated PR responses and small
pytest suites. No real project branches or GitHub PRs are changed by the tests.
