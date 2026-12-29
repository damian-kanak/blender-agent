"""Review an existing Experiment 12 run without Blender or OpenAI."""

import argparse
import asyncio
import json
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from blender_agent.agents.reviewer import MockReviewProvider, ReviewerAgent


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path, help="Experiment 12 output directory")
    parser.add_argument("--target", required=True, help="Expected new object name")
    args = parser.parse_args()

    reviewer = ReviewerAgent(MockReviewProvider())
    report = await reviewer.review_run(
        args.run_dir,
        args.target,
        "Create one motorcycle tyre mesh, 0.60 m outside diameter.",
    )

    payload = asdict(report)
    payload["target"] = args.target
    payload["provider"] = "mock-inventory"
    payload["llm_calls"] = 0
    payload["api_cost_usd"] = "0.00"

    report_path = args.run_dir / f"review_{uuid4().hex}.json"
    with report_path.open("x", encoding="utf-8") as file:
        json.dump(payload, file, indent=2)
        file.write("\n")

    print(json.dumps(payload, indent=2))
    print("Review saved:", report_path.resolve())
    return 0 if report.inventory_passed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
