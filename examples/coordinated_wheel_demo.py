"""Experiment 19B coordinated wheel. Offline simulation by default; --blender uses an isolated scene."""
import argparse
import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from blender_agent.blender.orchestration import write_json
from blender_agent.blender.scene_isolation import isolated_scene
from blender_agent.coordination.wheel_blender import run_coordinated_wheel_assembly
from supervised_demo import confirm


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", action="store_true")
    parser.add_argument("--yes", action="store_true", help="Auto-approve Blender edits (non-interactive)")
    args = parser.parse_args()
    folder = Path("output/multimodal") / uuid4().hex
    print("Coordination report:", (folder / "coordination_report.json").resolve(), flush=True)
    approve = (lambda _question: True) if args.yes else confirm
    run_id = folder.name
    if not args.blender:
        _, _, document = await run_coordinated_wheel_assembly(
            folder, run_id=run_id, approve=approve,
        )
    else:
        name = "Wheel19B_" + folder.name[:12]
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
                        _, _, document = await run_coordinated_wheel_assembly(
                            folder,
                            run_id=run_id,
                            session=session,
                            scene_id=scene_id,
                            approve=approve,
                        )
        except Exception as error:
            folder.mkdir(exist_ok=True, parents=True)
            write_json(folder / "transport_failure.json", {
                "status": "failed", "reason": type(error).__name__,
            })
            print("Check Blender and retry:", error)
            return 2
    print(json.dumps({
        k: document[k] for k in (
            "status", "scene_mode", "preview_source", "planning_source", "captures",
        ) if k in document
    }, indent=2))
    return {"success": 0, "failed": 2}.get(document.get("status"), 1)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))