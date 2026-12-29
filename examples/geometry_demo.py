"""Experiment 14A: inspect an existing mesh or explicitly create a test tyre."""
import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from blender_agent.blender.geometry import inspect_geometry
from blender_agent.blender.fixture import create_tyre_fixture


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--target", help="Exact existing mesh name (read-only)")
    mode.add_argument("--fixture", action="store_true",
                      help="Add one new test tyre in a disposable scene, then inspect it")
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
            try:
                target = args.target
                if args.fixture:
                    print("Adding one test tyre; use a disposable Blender scene.")
                    target = await create_tyre_fixture(session)
                    print("Fixture:", target)
                report = await inspect_geometry(session, target)
            except RuntimeError as error:
                print(f"Geometry experiment stopped: {error}", file=sys.stderr)
                return 2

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
