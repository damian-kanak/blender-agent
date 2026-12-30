"""Experiment 14B: run the entire offline tyre workflow in one command."""
import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from blender_agent.blender.orchestration import run_fixture_workflow


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", action="store_true", required=True,
                        help="Explicitly add one test tyre in a disposable scene")
    parser.parse_args()
    run_dir = Path("output") / "orchestration" / uuid4().hex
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
    print("Use a disposable Blender scene in Object Mode. One tyre may be added.")
    print("No paid API calls. Run directory:", run_dir)
    try:
        async with stdio_client(server) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                report = await run_fixture_workflow(session, run_dir)
    except Exception as error:
        print(f"Workflow/transport error: {error}", file=sys.stderr)
        if (run_dir / "report.json").is_file():
            print("Report:", (run_dir / "report.json").resolve())
        return 2
    print(json.dumps(report, indent=2, allow_nan=False))
    print("Report:", (run_dir / "report.json").resolve())
    return {"needs_visual_review": 0, "rejected": 1, "failed": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
