"""Experiment 16. Offline by default. Blender mode creates a new disposable scene."""
import argparse
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from blender_agent.agents.assembly import assemble
from blender_agent.blender.observation import checked_text
from blender_agent.blender.orchestration import write_json
from supervised_demo import confirm


@asynccontextmanager
async def isolated_scene(session, name):
    # Avoid guessing which window to switch in multi-window sessions.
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
    if type(previous) is not int or type(current) is not int or previous == current:
        raise ValueError("Invalid scene identity")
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
    parser.add_argument("--blender", action="store_true", help="Create an isolated scene and approve each edit")
    parser.add_argument("--paid", action="store_true", help="Request approval before each billed proposal")
    args = parser.parse_args()
    folder = Path("output/assembly") / uuid4().hex
    print("Report:", (folder / "report.json").resolve(), flush=True)
    if not args.blender:
        report = await assemble(folder, paid=args.paid, approve=confirm)
    else:
        name = "Wheel16_" + folder.name[:12]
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
                        report = await assemble(folder, session=session, scene_id=scene_id,
                                                paid=args.paid, approve=confirm)
        except Exception as error:
            folder.mkdir(exist_ok=True, parents=True)
            failure = {"status": "failed", "stage": "transport_or_scene", "scene": name,
                       "reason": type(error).__name__}
            path = folder / "report.json"
            write_json(folder / "transport_failure.json" if path.exists() else path, failure)
            print("Check the Blender window and report before retrying.")
            return 2
    print(json.dumps({k: v for k, v in report.items() if k != "components"}, indent=2))
    return {"success": 0, "failed": 2}.get(report["status"], 1)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
