"""Experiment 18. Offline by default; Blender and paid paths need explicit flags."""
import argparse
import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from assembly_demo import isolated_scene
from blender_agent.agents.multimodal_feedback import (
    bounded_multimodal_estimate,
    run_multimodal_assembly,
)
from blender_agent.blender.orchestration import write_json
from supervised_demo import confirm


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", action="store_true",
                        help="Create an isolated scene and execute proposals in Blender")
    parser.add_argument("--paid", action="store_true",
                        help="Request approval before each billed text proposal")
    parser.add_argument("--live-vision", action="store_true",
                        help="Request approval before each billed visual review")
    parser.add_argument("--estimate", action="store_true",
                        help="Verify pricing and print the bounded multimodal estimate")
    args = parser.parse_args()
    if args.estimate:
        print(json.dumps(bounded_multimodal_estimate(
            paid=args.paid,
            blender=args.blender or args.live_vision,
            live_vision=args.live_vision,
        ), indent=2))
        return 0
    folder = Path("output/multimodal") / uuid4().hex
    print("Report:", (folder / "report.json").resolve(), flush=True)
    if args.live_vision and not args.blender:
        print("Live vision requires a Blender scene with captured angle sheets.")
        return 2
    if not args.blender:
        report = await run_multimodal_assembly(
            folder, paid=args.paid, live_vision=args.live_vision, approve=confirm,
        )
    else:
        name = "Wheel18_" + folder.name[:12]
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
                        report = await run_multimodal_assembly(
                            folder, session=session, scene_id=scene_id,
                            paid=args.paid, live_vision=args.live_vision,
                            approve=confirm,
                        )
        except Exception as error:
            folder.mkdir(exist_ok=True, parents=True)
            failure = {"status": "failed", "stage": "transport_or_scene", "scene": name,
                       "reason": type(error).__name__}
            path = folder / "report.json"
            write_json(folder / "transport_failure.json" if path.exists() else path, failure)
            print("Check the Blender window and report before retrying.")
            return 2
    summary = {k: v for k, v in report.items() if k != "components"}
    print(json.dumps(summary, indent=2))
    return {"success": 0, "failed": 2}.get(report["status"], 1)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))