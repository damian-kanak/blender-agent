"""Reuse a perception run. Default: simulated billing, no network."""
import argparse
import asyncio
import json
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from blender_agent.agents.visual_reviewer import VisualReviewer, prepare_review
from blender_agent.budget.ledger import SpendingLedger
from blender_agent.llm.vision import MODEL, VisionGateway, VisionResponse, estimate


class SimulatedVisionProvider:
    model = MODEL

    async def generate(self, prompt, image, max_output_tokens):
        return VisionResponse(
            text=json.dumps({
                "verdict": "uncertain",
                "findings": ["Simulation: no visual interpretation was performed."],
                "requested_checks": ["Inspect the actual angle sheet."],
            }),
            input_tokens=1800,
            output_tokens=100,
        )


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--target", required=True)
    parser.add_argument("--live", action="store_true", help="Authorise one billed OpenAI request")
    args = parser.parse_args()
    prompt, image = await prepare_review(args.run_dir, args.target)
    plan = estimate(prompt)
    print("Model:", MODEL)
    print("Image dimensions:", image.size)
    print("Estimated text/schema allowance:", plan.text_tokens)
    print("Image token allowance:", plan.image_tokens)
    print("Maximum output tokens:", plan.max_output_tokens)
    print("Reserved estimate (USD):", plan.reserved_usd)

    with TemporaryDirectory() as tmp:
        if args.live:
            from blender_agent.config import LEDGER_PATH, load_config
            from blender_agent.llm.vision_provider import OpenAIVisionProvider
            config = load_config()
            # Same persistent budget and 90% usable limit as the modeller.
            ledger = SpendingLedger(LEDGER_PATH)
            limit = Decimal(config["OPENAI_BUDGET_USD"]) * Decimal("0.90")
            print("Current shared ledger:", ledger.totals())
            print("Usable shared limit:", limit)
            print("The angle sheet and review prompt will be sent to OpenAI.")
            if input("Make one paid API request? [y/N]: ").strip().lower() != "y":
                return
            provider = OpenAIVisionProvider(config["OPENAI_API_KEY"])
        else:
            ledger = SpendingLedger(Path(tmp) / "simulation.db")
            limit = Decimal("0.09")
            provider = SimulatedVisionProvider()

        before = ledger.totals()["spent"]
        report, usage = await VisualReviewer(
            VisionGateway(provider, ledger, limit),
        ).review(prompt, image)
        totals = ledger.totals()
        payload = {
            **asdict(report),
            **usage,
            "mode": "live_model_opinion" if args.live else "simulation_not_assessed",
            "model": MODEL,
            "target": args.target,
            "ledger_spent_delta_usd": str(totals["spent"] - before),
            "reserved_usd": str(totals["reserved"]),
        }
        path = args.run_dir / f"visual_review_{uuid4().hex}.json"
        with path.open("x", encoding="utf-8") as file:
            json.dump(payload, file, indent=2)
            file.write("\n")
        print(json.dumps(payload, indent=2))
        print("Report:", path.resolve())


if __name__ == "__main__":
    asyncio.run(main())
