"""Experiment 17. Offline by default. Paid modelling needs approval for each request."""
import argparse
import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from assembly_demo import isolated_scene
from blender_agent.agents.live_wheel import bounded_experiment_estimate, run_live_wheel
from blender_agent.blender.orchestration import write_json
from supervised_demo import confirm


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", action="store_true",
                        help="Create an isolated scene and approve each edit")
    parser.add_argument("--paid", action="store_true",
                        help="Request approval before each billed proposal")
    parser.add_argument("--estimate", action="store_true",
                        help="Verify pricing and print the bounded experiment estimate")
    args = parser.parse_args()
    if args.estimate:
        estimate = bounded_experiment_estimate()
        print(json.dumps(estimate, indent=2))
        return 0
    folder = Path("output/live_wheel") / uuid4().hex
    print("Report:", (folder / "report.json").resolve(), flush=True)
    if not args.blender:
        report = await run_live_wheel(folder, paid=args.paid, approve=confirm)
    else:
        name = "Wheel17_" + folder.name[:12]
        print("Disposable scene:", name, flush=True)
        params = StdioServerParameters(
            command="uvx", args=["mcp-for-blender"],
            env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"],
                 "BLENDER_MCP_SAFE_MODE": "1", "DISABLE_TELEMETRY": "true"},
        )
        try:
            async with stdio_client(params) as streams:
                async with ClientSession(*streams) as session:
                    await session.initialize()
                    async with isolated_scene(session, name) as scene_id:
                        report = await run_live_wheel(
                            folder, session=session, scene_id=scene_id,
                            paid=args.paid, approve=confirm,
                        )
        except Exception as error:
            folder.mkdir(exist_ok=True, parents=True)
            failure = {"status": "failed", "stage": "transport_or_scene", "scene": name,
                       "reason": type(error).__name__}
            path = folder / "report.json"
            write_json(folder / "transport_failure.json" if path.exists() else path, failure)
            print("Check the Blender window and report before retrying.")
            return 2
    summary = {key: value for key, value in report.items()
               if key not in {"baseline", "candidate"}}
    print(json.dumps(summary, indent=2))
    return {"success": 0, "failed": 2}.get(report["status"], 1)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
