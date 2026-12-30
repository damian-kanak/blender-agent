# Coding agent instructions

The lead coding agent owns implementation, testing, verification and PR handoff. On
handoff, the next lead takes over the same branch and PR. Use the
[Development Orchestrator](docs/development-orchestrator.md) for workflow
checks. Only the human owner performs the final merge. Coding agents never merge PRs.

## Start or resume

1. Read these instructions, the relevant experiment notes, existing code and
   tests. Use Python 3.11+ in the project environment. Run
   `python tools/development.py status --online` before editing. Check the
   branch, SHA, local changes, all worktrees, origin, PR and evidence. If
   offline, use `status` and flag any unverified remote state.
2. Check existing local and remote branches and open PRs for the same task.
   Resume the existing implementation and review feedback. Never create a
   competing implementation or an extra worktree to bypass a blocker.
   Preserve unrelated files, including untracked work. If ownership or the
   intended branch is unclear, pause conflicting changes and ask the owner.
3. For a new experiment, start on clean main and run
   `python tools/development.py start experiment-15-example` with the correct
   experiment name. For other major changes use a dedicated feature branch
   from updated main. Never implement directly on main.
4. Before implementation begins, define the complete acceptance checklist in
   `docs/acceptance/<branch>.json` using the full branch name. Commit that file
   alone as the first branch commit. Keep it unchanged. On resumption verify
   the original checklist. Report a missing or late checklist instead of
   rewriting history or retroactively claiming compliance.

## Implement and verify

- Keep changes scoped. Reuse existing components and budget safeguards. Update
  tests and documentation with behaviour changes. Stage only intended files.
- Run focused tests with `python -m pytest -q tests/test_development.py` or
  the relevant test path. Commit the work, then run
  `python tools/development.py test` for full regression evidence. Diagnose
  failures, fix them and retest the final commit. Use `python -m pytest -q`
  for diagnostics. Report any blocked operation and preserve the blocker.
- Verify every predefined criterion separately against the exact full SHA.
  Use exactly the committed names and record actual pass/fail results. Follow the
  [evidence format](docs/development-orchestrator.md#acceptance-evidence).
  Keep generated evidence in ignored `output/`. Never reuse a pass from
  another commit or certify an unperformed manual check.
- Use offline mocks by default. Do not read credentials or make paid API
  calls without explicit approval. Confirm a disposable Blender scene is
  ready before live tests. Preserve existing geometry.

## Review and handoff

1. For every major change, push only the feature branch and open or update
   one PR against main for review. Include scope, test results, tested SHA,
   acceptance evidence, limitations and outstanding decisions. Verify the
   remote PR head matches the tested commit. Refresh verification and PR
   notes after each follow-up commit.
2. Run `python tools/development.py finish` when acceptance evidence is
   available. A PR can be open while acceptance is pending. Report missing,
   stale or failed checks explicitly. Never present a blocked finish as ready
   to merge. For proposed closure use `python tools/development.py abandon`.
   Modelling experiments (`experiment-*` branches or
   `"modelling_experiment": true` in the checklist) also require
   `output/evidence/pr_evidence.json` at the tested commit and embedded
   visual evidence in the PR description, plus geometry, API cost, timing and
   limitations copied from existing local run artifacts. Use
   `python tools/development.py prepare-pr-evidence` to build that file and a
   PR description snippet from `output/multimodal/<run-id>/report.json`.
   Non-modelling work should set `"modelling_experiment": false` when
   screenshots are not required.
3. Both operations prepare plans only. Hand the final merge to the human
   owner. An abandoned experiment may be deleted only after explicit human
   approval for that branch, commit and scope. Obtain approval before closing
   a PR, discarding changes, force-pushing or removing branches or worktrees.
   Reuse its ID only after all conflicting local and origin branches are gone.
   Start the replacement with a fresh checklist and fresh evidence.
4. Recheck online status. Hand off the branch, commit, PR link, changed files,
   verification results, unresolved issues and next action. Keep this context
   in the PR so another agent can resume without the previous chat.
