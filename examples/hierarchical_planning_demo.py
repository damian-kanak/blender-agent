"""Experiment 19A. Offline simulation by default; --blender uses an isolated scene."""
import argparse
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from blender_agent.agents.hierarchical_planning import run_hierarchical_plan
from blender_agent.blender.observation import checked_text
from blender_agent.blender.orchestration import write_json
from supervised_demo import confirm


@asynccontextmanager
async def isolated_scene(session, name):
    code = f"""import bpy, json
windows = bpy.context.window_manager.windows
if len(windows) != 1 or bpy.context.mode != "OBJECT":
    raise ValueError("Use one Blender window in Object Mode")
window = windows[0]
previous = window.scene
if bpy.data.scenes.get({name!r}) is not None:
    raise ValueError("Scene name already exists")
wheel = bpy.data.scenes.new({name!r})
window.scene = wheel
print("WHEEL_SCENE:" + json.dumps([previous.session_uid, wheel.session_uid]))
"""
    text = checked_text(await session.call_tool("execute_blender_code", arguments={"code": code}))
    previous, current = json.loads(text.split("WHEEL_SCENE:", 1)[1])
    try:
        yield current
    finally:
        restore = f"""import bpy
windows = bpy.context.window_manager.windows
if len(windows) != 1 or windows[0].scene.session_uid != {current}:
    raise ValueError("Window or scene changed, refusing to switch")
previous = next(s for s in bpy.data.scenes if s.session_uid == {previous})
windows[0].scene = previous
print("WHEEL_RESTORED")
"""
        message = checked_text(await session.call_tool("execute_blender_code", arguments={"code": restore}))
        if not message.rstrip().endswith("WHEEL_RESTORED"):
            raise RuntimeError("Scene restoration not confirmed")


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", action="store_true")
    parser.add_argument("--paid", action="store_true")
    parser.add_argument("--yes", action="store_true", help="Auto-approve Blender edits (non-interactive)")
    args = parser.parse_args()
    folder = Path("output/multimodal") / uuid4().hex
    print("Report:", (folder / "report.json").resolve(), flush=True)
    approve = (lambda _question: True) if args.yes else confirm
    options = {"paid": args.paid, "approve": approve}
    if not args.blender:
        report = await run_hierarchical_plan(folder, **options)
    else:
        name = "Wheel19A_" + folder.name[:12]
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
                        report = await run_hierarchical_plan(
                            folder, session=session, scene_id=scene_id, **options,
                        )
        except Exception as error:
            folder.mkdir(exist_ok=True, parents=True)
            write_json(folder / "transport_failure.json", {
                "status": "failed", "reason": type(error).__name__,
            })
            print("Check Blender and retry:", error)
            return 2
    print(json.dumps({
        k: report[k] for k in (
            "status", "scene_mode", "preview_source", "planning_responses",
            "paid_responses", "settled_cost_usd",
        ) if k in report
    }, indent=2))
    return {"success": 0, "failed": 2}.get(report.get("status"), 1)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))