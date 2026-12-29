"""Experiment 12: verify a known tyre fixture, without an LLM."""

import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from blender_agent.blender.observation import (
    capture_target,
    checked_text,
    scene_delta,
    snapshot,
)


async def main():
    print("Use a disposable Blender scene. This adds one test tyre.")
    if input("Continue? [y/N]: ").strip().lower() != "y":
        return

    run_id = uuid4().hex
    name = "PerceptionTyre_" + run_id[:12]
    run_dir = Path("output") / "perception" / run_id
    run_dir.mkdir(parents=True, exist_ok=False)

    server = StdioServerParameters(
        command="uvx",
        args=["mcp-for-blender"],
        env={
            "PATH": os.environ["PATH"],
            "HOME": os.environ["HOME"],
            "BLENDER_MCP_SAFE_MODE": "1",
            "DISABLE_TELEMETRY": "true",
        },
    )
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            before = await snapshot(session)
            (run_dir / "before.json").write_text(json.dumps(before, indent=2))
            if name in before:
                raise RuntimeError("Test object already exists")

            code = f"""import bpy
import math

bpy.ops.mesh.primitive_torus_add(
    major_radius=0.24,
    minor_radius=0.06,
    rotation=(math.pi / 2, 0, 0),
    location=(2, 0, 0.30),
)
bpy.context.object.name = {name!r}
"""
            result = await session.call_tool(
                "execute_blender_code", arguments={"code": code}
            )
            print(checked_text(result))

            after = await snapshot(session)
            delta = scene_delta(before, after)
            (run_dir / "after.json").write_text(json.dumps(after, indent=2))
            (run_dir / "delta.json").write_text(json.dumps(delta, indent=2))
            print(json.dumps(delta, indent=2))

            if (
                delta["added"] != [name]
                or delta["removed"]
                or delta["type_changed"]
                or after[name] != "MESH"
            ):
                raise RuntimeError("Unexpected inventory change; inspect Blender")

            paths = await capture_target(session, [name], run_dir)
            for path in paths:
                print("Targeted preview saved:", path.resolve())
            print("Inventory verified. Inspect the angle sheet yourself.")
            print("LLM calls: 0")


if __name__ == "__main__":
    asyncio.run(main())
