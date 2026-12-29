import asyncio
import os
import json
import base64
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from blender_agent.config import PREVIEW_DIR

async def capture_scene(session):
    result = await session.call_tool(
        "look",
        arguments={
            "mode": "angles",
            "views": [
                "front",
                "right",
                "top",
                "three_quarter"
            ],
            "shading": "solid",
            "max_size": 1024
        }
    )

    output_dir = Path(PREVIEW_DIR)
    output_dir.mkdir(exist_ok=True)

    for index, content in enumerate(result.content):

        if content.type == "image":
            mime_type = getattr(content, "mime_type", None)
            if mime_type is None:
                mime_type = getattr(content, "mimeType", None)

            extension = {
                "image/png": "png",
                "image/jpeg": "jpg",
                "image/webp": "webp"
            }.get(mime_type, "bin")

            path = output_dir / f"preview_{index}.{extension}"

            path.write_bytes(
                base64.b64decode(content.data)
            )

            print(f"Image saved: {path.resolve()}")

        elif content.type == "text":
            print(content.text)

async def modify_scene(session):
    result = await session.call_tool(
        "execute_blender_code",
        arguments={
            "code": """
import bpy

name = "MCP_Test_Sphere"

if bpy.data.objects.get(name) is None:
    bpy.ops.mesh.primitive_uv_sphere_add(
        radius=0.5,
        location=(3, 0, 0)
    )
    bpy.context.object.name = name
    print("Sphere created")
else:
    print("Sphere already exists")
"""
        }
    )

    for content in result.content:
        if content.type == "text":
            print(content.text)


async def main():
    server = StdioServerParameters(
        command="uvx",
        args=["mcp-for-blender"],
        env={
            **os.environ,
            "BLENDER_MCP_SAFE_MODE": "1",
        },
    )

    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as session:

            # 1. Initialize connection
            await session.initialize()
            print("\nMCP connected")

            # 2. Discover available tools
            response = await session.list_tools()

            print(f"\nAvailable tools: {len(response.tools)}")

            for tool in response.tools:
                print(f"\nTool: {tool.name}")
                print(f"Description: {tool.description}")
                print(json.dumps(tool.input_schema, indent=2))

            # 3. Check Blender status
            result = await session.call_tool(
                "get_addon_status",
                arguments={}
            )

            print("\n--- BLENDER STATUS ---")

            for content in result.content:
                if content.type == "text":
                    print(content.text)

            # 4. Retrieve scene information
            tool_names = {tool.name for tool in response.tools}

            if "get_scene_info" in tool_names:
                result = await session.call_tool(
                    "get_scene_info",
                    arguments={}
                )

                print("\n--- SCENE INFORMATION ---")

                for content in result.content:
                    if content.type == "text":
                        print(content.text)
            else:
                print("get_scene_info is not available")

            
            # 5. Capture scene images
            await modify_scene(session)
            await capture_scene(session)





if __name__ == "__main__":
    asyncio.run(main())