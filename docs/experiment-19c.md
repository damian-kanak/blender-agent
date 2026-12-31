# Experiment 19C — Development coordination

## Goal

Reuse the Experiment 19B **coordinator** (`TaskAgent`, `run_coordinated_tasks`,
verification, checkpoints) together with the existing **Development Orchestrator**
(`tools/development.py`) to automate **software development** work as a
dependency-ordered task graph—not Blender modelling.

The design stays **model-agnostic** (no particular LLM or “solution model”) and
**IDE-agnostic** (no editor plugins; agents interact through stable contracts
and subprocess/file artifacts any tool can implement).

## Relationship to 19B and the orchestrator

| Layer | Responsibility |
|-------|----------------|
| **19B coordinator** | Order tasks, isolate context between steps, run verifiers, optional JSON checkpoints, bounded retries where marked `retry_safe`. |
| **Development Orchestrator** | Authoritative gates for branch hygiene, pytest regression, acceptance evidence, PR readiness (`status`, `test`, `finish`, `abandon`). |
| **19C development agents** | `TaskAgent` implementations that perform one development concern each and return `AgentExecutionResult` outputs the coordinator can verify. |

The orchestrator remains the **source of truth** for merge readiness and evidence
file shape (`output/evidence/*.json`). The coordinator is the **execution
engine** that sequences development steps and records per-task outcomes.

## Development task graph (conceptual)

Tasks are `TaskSpec` nodes (same graph validation as 19B) with development-specific
`kind` and `component` values:

| `kind` | Typical `component` | Purpose |
|--------|---------------------|---------|
| `setup` | `branch` | Ensure checklist commit order, clean worktree snapshot in outputs. |
| `plan` | `scope` | Emit or validate a bounded task list for the change (JSON plan doc, not live model calls in offline mode). |
| `implement` | `code` | Apply a scoped edit plan (patch application or scripted stub in tests). |
| `commit` | `git` | Commit only verified implementer-produced files; never push or merge. |
| `verify` | `tests` | Run `python tools/development.py test` or targeted pytest; surface `details` JSON. |
| `verify` | `acceptance` | Map checklist strings to pass/fail and write `output/evidence/acceptance.json`. |
| `orchestrate` | `finish` | Call `development.py finish` when prior gates pass; never merge. |
| `handoff` | `pr` | Record PR URL, tested SHA, blockers from inspector JSON for human merge. |

Dependencies encode real workflow order (e.g. implement → commit → tests →
acceptance → finish → handoff). Skipped tasks follow 19B rules when a
prerequisite fails.

Specifications are JSON dicts on each task (files allowed, max LOC delta, required
evidence keys). **No Blender fields.** Offline plans use deterministic providers
similar to `SimulatedPlanningProvider`.

## Agent responsibilities

Each agent implements `TaskAgent` (`supports`, `execute`, stable `agent_id`).
Agents must not embed IDE or model SDKs; they read/write the repo and call the
orchestrator CLI.

| Agent id | Supports | Executes | Outputs (examples) |
|----------|----------|----------|-------------------|
| `dev-branch-setup` | `setup` / `branch` | Confirm branch name, checklist ancestry, clean tree via inspector | `branch`, `checklist_path`, `dirty` |
| `dev-scope-planner` | `plan` / `scope` | Load or validate a frozen development plan JSON for the experiment | `task_ids`, `plan_fingerprint` |
| `dev-implementer` | `implement` / `code` | Apply a pre-approved change set (offline: fixture patch or no-op harness) | `files_touched`, `file_fingerprints`, `diff_stat` |
| `dev-commit` | `commit` / `git` | Commit verified implementer files after HEAD, path, fingerprint and checklist checks | `commit`, `files_committed`, `previous_head` |
| `dev-test-runner` | `verify` / `tests` | Run `development.py test`; fail on non-zero exit | `exit_code`, `pytest_summary`, `tests_evidence_commit` |
| `dev-acceptance-writer` | `verify` / `acceptance` | Verify criteria against observed results; write acceptance JSON | `criteria`, `acceptance_commit` |
| `dev-orchestrator-finish` | `orchestrate` / `finish` | Run `development.py finish`; require `awaiting_approval` or `ok` | `finish_status`, `pr_number` |
| `dev-handoff` | `handoff` / `pr` | Compose handoff blob from inspector + evidence paths | `tested_sha`, `blockers`, `pr_url` |

**Verifiers** (19B `TaskResultVerifier`) sit outside agents: e.g. reject test
agent results unless `tests.json` is `current` for HEAD, reject finish task unless
acceptance evidence is `current`.

## Non-goals (19C)

- Paid or live model API calls.
- Automatic PR merge (human owner only).
- Replacing `development.py` logic inside the coordinator; orchestrator commands
  stay subprocess boundaries.
- Cursor/VS Code/Copilot-specific integration.

## Acceptance criteria (branch checklist)

| Criterion | Intended proof |
|-----------|----------------|
| Development task graph model | Validated dev `TaskSpec` graphs, offline plan provider, specification schema tests. |
| Orchestrator-backed development agents | Each agent id above executes through `invoke_task_agent` with contract tests. |
| Coordinator-led development execution | `run_coordinated_tasks` runs a canned dev graph; execution order and skips match dependencies. |
| Verification before stage advancement | Failing tests block acceptance/finish tasks; verifier unit tests. |
| Development run checkpoints | JSON checkpoints with plan fingerprint; offline resume where safe (no dirty-tree restore). |
| Offline end-to-end development workflow | Single demo/test path: plan → implement (fixture) → test → acceptance → finish plan, zero paid usage. |

## Implementation stages (after C1 design)

| Stage | Scope | Deliverable |
|-------|--------|-------------|
| **C1** | Design | This document + acceptance checklist only. |
| **C2** | Task model | `development` package: `DevTaskSpec` helpers, graph validation, deterministic plan provider, spec validation before mutation. |
| **C3** | Agents (read-only) | TaskAgents for branch setup, test runner, acceptance writer calling orchestrator read-only / `test` only. |
| **C4** | Agents (mutate) | Implementer agent with fixture patch; commit agent for verified local commits; still offline. |
| **C5** | Coordinator wiring | Mandatory commit stage in workflow graph (C5.1); resolve commit bindings from implementer outputs before execution (C5.2); scope planner agent + `run_partial_development_coordination()` for branch → scope → implement → commit → tests in a disposable repo, with continuity checks and skip propagation (C5.3, partial execution only—not full acceptance); enforce branch/HEAD continuity from prior coordinator dependencies before mutation and testing (`worktree_continuity.py`, C5.3a); extend through `record_acceptance` with verified test evidence, commit continuity, and independent observations (`run_acceptance_development_coordination()`, C5.4); `OrchestratorFinishAgent` calling `development.py finish` with acceptance/HEAD gates and verified `awaiting_approval` only (C5.5); read-only `PrHandoffAgent` after verified finish with inspector PR URL, tested SHA, approval status and blockers (C5.6); later: full coordinated graph. |
| **C6** | Checkpoints | Dev checkpoints + resume policy (stricter than modelling; refuse resume on dirty worktree). C6.1 records repository, branch, HEAD and cleanliness snapshots. C6.2 resumes only after successful `scope_plan` or `commit_change` when repository, branch, HEAD and plan match and both saved and current worktrees are clean; interrupted attempts, completed runs and later stages fail closed before mutation. |
| **C7** | E2E offline demo | Example script + regression test mirroring a miniature experiment branch workflow. Manual test: `python3 examples/offline_development_e2e_demo.py --json --with-recovery`. |

## Risks and open decisions

- **Resume after implement**: Git dirty state may make checkpoint resume unsafe;
  default to blocked resume unless worktree matches checkpoint snapshot metadata.
- **Implementer abstraction**: Start with applying unified diffs from plan artifacts;
  defer generative authoring to later experiments.
- **PR creation**: Optional task vs human-only; `finish` already requires an open PR.