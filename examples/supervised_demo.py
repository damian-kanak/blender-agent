"""Experiment 15. Offline by default. Explicit opt-in for Blender or paid modelling."""
import argparse
import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from blender_agent.agents.supervised import run_loop
from blender_agent.blender.orchestration import write_json


def confirm(question):
    try:
        return input(question + " [y/N] ").strip().lower() == "y"
    except EOFError:
        return False


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", action="store_true",
                        help="Use a disposable Blender scene and approve each edit")
    parser.add_argument("--paid", action="store_true",
                        help="Ask permission before each paid model request")
    args = parser.parse_args()
    folder = Path("output/supervised") / uuid4().hex
    path = folder / "report.json"
    print("Report:", path.resolve(), flush=True)
    if not args.blender:
        result = await run_loop(folder, paid=args.paid, approve=confirm)
    else:
        server = StdioServerParameters(
            command="uvx", args=["mcp-for-blender"],
            env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"],
                 "BLENDER_MCP_SAFE_MODE": "1", "DISABLE_TELEMETRY": "true"},
        )
        try:
            async with stdio_client(server) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await run_loop(folder, session=session, paid=args.paid, approve=confirm)
        except Exception as error:
            if not path.exists():
                folder.mkdir(parents=True, exist_ok=True)
                write_json(path, {"status": "failed", "stage": "transport",
                                  "reason": type(error).__name__, "run_id": folder.name})
            print("Blender transport failed. Inspect the report before retrying.")
            return 2
    print(json.dumps({k: v for k, v in result.items() if k != "attempts"}, indent=2))
    return {"success": 0, "failed": 2}.get(result["status"], 1)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
