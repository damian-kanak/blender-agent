import asyncio
import os
from decimal import Decimal
from pathlib import Path
from datetime import datetime
from dotenv import dotenv_values
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from blender_agent.budget_guard import ModelPricing
from blender_agent.spending_ledger import SpendingLedger
from blender_agent.model_gateway import ModelGateway
from blender_agent.openai_provider import OpenAIProvider
from blender_agent.code_validator import CodeValidator
from blender_agent.main import capture_scene


async def main():

    config = dotenv_values(".env")

    required_fields = [
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
        "OPENAI_INPUT_RATE",
        "OPENAI_OUTPUT_RATE",
        "OPENAI_BUDGET_USD"
    ]

    for field in required_fields:
        if not (config.get(field) or "").strip():
            raise ValueError(f"Missing configuration: {field}")

    provider = OpenAIProvider(
        api_key=config["OPENAI_API_KEY"],
        model=config["OPENAI_MODEL"]
    )

    gateway = ModelGateway(
        provider=provider,
        ledger=SpendingLedger("data/openai_spending.db"),
        pricing=ModelPricing(
            input_rate=Decimal(config["OPENAI_INPUT_RATE"]),
            output_rate=Decimal(config["OPENAI_OUTPUT_RATE"])
        ),
        model=config["OPENAI_MODEL"],
        limit=Decimal(config["OPENAI_BUDGET_USD"]) * Decimal("0.90")
    )

    validator = CodeValidator()

    server = StdioServerParameters(
        command="uvx",
        args=["mcp-for-blender"],
        env={
            "PATH": os.environ["PATH"],
            "HOME": os.environ["HOME"],
            "BLENDER_MCP_SAFE_MODE": "1"
        }
    )

    # instruction = input("Modelling instruction: ").strip()

    # if not instruction:
    #     return

    instruction = (
        "Create a motorcycle front wheel with a black rubber tyre, "
        "metallic aluminium rim, five spokes and two brake discs. "
        "The outer diameter should be 0.60 metres. "
        "Position the wheel at X=2, Y=0, Z=0.30."
    )

    print(f"\nModelling instruction: {instruction}")

    async with stdio_client(server) as (read, write):

        async with ClientSession(read, write) as session:

            await session.initialize()

            print("\nConnected to Blender")

            # 1. Inspect the scene

            # scene = await session.call_tool(
            #     "get_scene_info",
            #     arguments={}
            # )

            scene = await session.call_tool(
                "get_scene_info",
                arguments={}
            )

            scene_context = "\n".join(
                content.text
                for content in scene.content
                if content.type == "text"
            )

            if (
                scene.is_error
                or not scene_context.strip()
                or scene_context.strip().lower().startswith("error")
            ):
                print("\nScene inspection failed:")
                print(scene_context)
                print("Aborting before contacting the AI model.")
                return

            print("\n--- SCENE CONTEXT ---")
            print(scene_context)

            if scene.is_error:
                raise RuntimeError("Scene inspection failed")

            scene_context = "\n".join(
                content.text
                for content in scene.content
                if content.type == "text"
            )

            print("\n--- SCENE CONTEXT ---")
            print(scene_context)

            # 2. Construct the model prompt

            prompt = f"""
You are a Blender geometry modelling agent.

User instruction:
{instruction}

Current scene:
{scene_context}

Modelling conventions:
- X axis: motorcycle length
- Y axis: wheel axle
- Z axis: vertical
- Units: metres

Rules:
- Generate Blender Python code using bpy.
- Create new geometry only.
- Do not delete or modify existing objects.
- Do not access files, networks or external programs.
- Give new objects descriptive names.
- Return exactly one complete fenced Python code block.
"""

            # 3. Generate code

            response = await gateway.generate(
                agent="modeller",
                prompt=prompt,
                max_output_tokens=6000
            )

            # 4. Validate code

            try:
                code = validator.prepare(response.text)
            except (ValueError, SyntaxError) as error:
                print(f"\nCode rejected: {error}")
                print("\n--- RAW MODEL RESPONSE ---")
                print(response.text)
                print("\nNo code was executed.")
                return

            print("\n--- GENERATED CODE ---")
            print(code)

            # Preserve generated code

            output_dir = Path("output/generated")
            output_dir.mkdir(parents=True, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            code_path = output_dir / f"model_{timestamp}.py"
            code_path.write_text(code, encoding="utf-8")

            print(f"\nGenerated code saved: {code_path}")

            # 5. Request human approval

            approval = input(
                "\nExecute this code in Blender? [y/N]: "
            ).strip().lower()

            if approval != "y":
                print("Execution cancelled")
                return

            # 6. Execute through MCP

            result = await session.call_tool(
                "execute_blender_code",
                arguments={"code": code}
            )

            execution_output = "\n".join(
                content.text
                for content in result.content
                if content.type == "text"
            )

            print("\n--- EXECUTION RESULT ---")
            print(execution_output)

            if (
                result.is_error
                or execution_output.strip().lower().startswith("error")
            ):
                print("Execution failed.")
                return

            # 7. Capture visual result

            await capture_scene(session)

            print("\n--- TOTAL EXPENDITURE ---")
            print(gateway.ledger.totals())


            if __name__ == "__main__":
                asyncio.run(main())

            # 6. Execute through MCP

            execution_output = "\n".join(
                content.text
                for content in result.content
                if content.type == "text"
            )

            print("\n--- EXECUTION RESULT ---")
            print(execution_output)

            if (
                result.is_error
                or execution_output.strip().lower().startswith("error")
            ):
                print("Execution failed. Skipping screenshot capture.")
                return

            # 7. Capture visual result

            await capture_scene(session)

            print("\n--- TOTAL EXPENDITURE ---")
            print(gateway.ledger.totals())


if __name__ == "__main__":
    asyncio.run(main())