"""Experiment 14A: inspect an existing tyre in the live Blender scene."""
import argparse
import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from blender_agent.blender.geometry import inspect_geometry


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", required=True, help="Exact existing mesh name")
    args = parser.parse_args()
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
            report = await inspect_geometry(session, args.target)

    output = Path("output") / "geometry"
    output.mkdir(parents=True, exist_ok=True)
    path = output / f"geometry_{uuid4().hex}.json"
    with path.open("x", encoding="utf-8") as file:
        json.dump(report, file, indent=2, allow_nan=False)
        file.write("\n")
    print(json.dumps(report, indent=2, allow_nan=False))
    print("Report saved:", path.resolve())
    # AABB candidates are not definitive collisions and do not fail the size check.
    return 0 if report["spec_matches"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
