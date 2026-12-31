# Experiment 19B — Reusable agent coordination

## Coordinated wheel in Blender (deterministic, no paid calls)

Requires Blender with MCP connected. From the repository root:

```bash
uv run python examples/coordinated_wheel_demo.py --blender --yes
```

This runs the motorcycle front-wheel task graph through the coordinator with
`SimulatedPlanningProvider` and simulation modelling only (`paid=False` is
enforced). Mesh work happens in an isolated scene; captures and
`coordination_report.json` land under `output/multimodal/<run-id>/`.
Tyre and assembly `look` sheets are taken right after those coordinator tasks
finish so later meshes do not make the assembly sheet identical to tyre-only
framing.

Wheel checkpoint resume remains disabled until Blender scene state can be
restored safely alongside coordination checkpoints.

## Evidence

Tracked captures: `docs/experiment-19b/evidence/` (see `SOURCE.txt` for the
source run id).