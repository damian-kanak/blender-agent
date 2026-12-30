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
  are preserved, including historical ones. No automatic push or worktree creation.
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
  the PR number, base, commit and verified criteria for human merge approval.
- **abandon** prepares a preservation checklist with branch, commit, remote
  backup status and available PR number. It rejects main, merged PRs and
  mismatched PR heads. An unsynced or unavailable backup needs independent
  verification. A plan alone does not authorize closure.

Neither finish nor abandon executes a merge, closes a PR, resets files or
deletes a branch. Obtain explicit approval for the exact branch and commit
before performing any such action separately. Recheck if HEAD changes.

## Acceptance evidence

After committing and checking the experiment, have the reviewer or CI record
the actual checks in ignored `output/evidence/acceptance.json`. Replace the
placeholder with the full SHA tested. Define the criteria for the experiment
before review. Every named value must be JSON true to pass.

```json
{"commit":"<full tested SHA>","result":"passed","criteria":{"target identified":true,"capture verified":true}}
```

The orchestrator validates this assertion against HEAD and requires a nonempty
checklist. It cannot determine whether the reviewer omitted a requirement or
performed a manual check. Existing summary-only records still work with the
inspector but need named checks for finish. Never relabel evidence for a newer
commit.

## Regression tests

Run `python -m pytest -q tests/test_development.py` for the CLI tests. They use
temporary repositories, local bare remotes, simulated PR responses and small
pytest suites. No real project branches or GitHub PRs are changed by the tests.
