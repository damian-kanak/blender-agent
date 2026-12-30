# Experiment 19A — Hierarchical planning

## Goal

Decompose a high-level motorcycle front-wheel instruction into a dependency-ordered
task graph, then execute each component with the existing supervised modelling loop.

## Offline run

From the repository root:

```bash
python -c "
import asyncio
from pathlib import Path
from uuid import uuid4
from blender_agent.agents.hierarchical_planning import run_hierarchical_plan

async def main():
    run = Path('output/multimodal') / uuid4().hex
    report = await run_hierarchical_plan(run)
    print(report['status'], run / 'report.json')

asyncio.run(main())
"
```

Planning defaults to the deterministic `SimulatedPlanningProvider`. Component
modelling uses the Experiment 15/16 simulation path (zero paid requests).

## PR evidence

1. Copy or commit preview PNGs under a tracked `docs/experiment-19a/…` path.
2. Run `python tools/development.py prepare-pr-evidence` with `--publish` mappings
   from each `artifact_path` in the run directory to the published raw URLs.
3. Paste `output/evidence/pr_description_snippet.md` into the experiment PR.
4. Record acceptance evidence and run `test` / `finish`.

## Limitations

- No parallel task execution; tasks run strictly in topological order.
- The offline planner only expands the initial motorcycle front-wheel scenario.
- Hub and brake discs are simulated or supervised meshes; spokes are not modelled.
- Paid planning uses a separate approval gate from paid component proposals.