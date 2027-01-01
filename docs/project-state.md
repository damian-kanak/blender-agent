# Project State Inspector

Run from a checkout with a commit, Python 3.11+ and Git. No editor, Blender,
model provider or project dependencies are required.

```sh
python3 tools/project_state.py
python3 tools/project_state.py --online --write
```

The first command prints one compact JSON object. The second also refreshes
`output/project_state.json` and queries the remote and GitHub. The flags are
independent. Only `--write` publishes a file. It atomically replaces the generated
report under ignored `output/`. The inspector never fetches, switches branches,
cleans files, runs tests or repairs discrepancies. Exit 0 means inspection
completed, even with issues. Exit 2 indicates a command or inspection error.

## Reading the report

- `branch` is null on detached HEAD. `commit` is the full Git object ID.
  `worktrees` lists registered paths in sorted order with each branch, commit,
  current-checkout flag and `dirty` value. Staged, unstaged and untracked files
  count as changes. Ignored files are excluded.
- Each `dirty` value is `true` for changes, `false` for a verified clean checkout,
  or `null` for unknown. Missing or inaccessible paths, a different repository
  at the registered path, and failed or warning-producing Git status checks
  give unknown. Top-level `dirty` and `changes` cover only the current checkout.
  `changes` contains sorted Git porcelain XY entries or `null` on status failure.
- `multiple_worktrees` flags more than one registration even if all are clean.
  `dirty_worktree` flags changes here and `dirty_linked_worktree` flags changes
  elsewhere. `worktree_status_unknown` flags any unknown result. Inspect the
  individual entries for affected paths. `prunable_worktree` is independent.
  The inspector never prunes, repairs or switches worktrees.
- `remote.source` is cached by default. Counts compare HEAD with the configured
  upstream, falling back to origin and the same branch name. A cached match
  can be out of date. With `--online`, Git reads the advertised branch tip
  with ls-remote. A tip absent locally gives `different_unknown_history`.
- Offline PR status is `not_checked`. Online lookup uses authenticated GitHub
  CLI for this repository and branch. It prefers an open same-repository PR,
  then the highest number. `none` means no match, `unavailable` means lookup
  failed. Check draft, review and head match independently.
- `issues` flags discrepancies and evidence gaps. Repeated inspection of
  unchanged inputs on the same machine produces identical JSON. Reports
  contain local paths and filenames. Review before sharing.

## Recording verification

Keep local evidence in `output/evidence/tests.json` and
`output/evidence/acceptance.json`. Each is a separate assertion from the
person or CI job that performed that check. Capture the full SHA with
`git rev-parse HEAD` **before** checking a clean checkout. Confirm the
same SHA and clean state afterwards. Save each result only after observing
the corresponding outcome. For example, a test record has this shape.

```json
{"commit":"ea62ef803c9ef5c277c865f9742be788b3edef6e","result":"passed"}
```

Allowed outcomes are `passed`, `failed` and `pending`. The inspector trusts
these local assertions. It never infers success from file times or PR text.
`current` means an exact HEAD match, covering only committed content. A dirty
checkout can contain untested edits. Other commits are `stale`, even if their
trees match. Absent records are `missing`, absent IDs are `unverified`, and
malformed records are `invalid`. Historical Experiment 14B reports under
`output/orchestration/*/report.json` appear separately as unverified context.
Their workflow verdict alone cannot certify acceptance for a commit.

`patch_generation_runs` lists wheel feature patch preparation runs discovered
under `output/feature_patch_review/runs/<run-id>/`, plus a legacy
`_review_root` entry when `output/feature_patch_review/preparation.json`
exists. Each row reports run ID, top-level `status`/`failure_reason`/`cost` when
preparation is well-formed, independent `records` for preparation, diagnostics
and recovery (each with artifact path, failure reason and cost view), artifact
paths (including `patch_recovery.json` and `recovered_canonical.patch` when
present), and `record_status` (`ok`, `partial`, `missing`, or `malformed`).
Legacy `_review_root` includes a provenance note that co-located artifacts may
span separate requests. Settled costs without billing evidence report as
`unknown`, not zero. Unreadable files, symlinks outside the repo, and per-run
inspection errors are reported in `artifact_issues` or `detail` without aborting
the overall inspection. Diagnostics and patch bodies are not inlined; model text
and credentials never appear in the inspector JSON.

Run `uv run pytest -q tests/test_project_state.py` for isolated Git fixtures
and `uv run pytest -q` for the full regression suite.
