"""Read back Blender state and capture explicitly targeted evidence."""

import base64
import json
from pathlib import Path

SNAPSHOT_MARKER = "BLENDER_AGENT_SNAPSHOT:"
SNAPSHOT_CODE = """import bpy
import json

objects = [
    {"name": obj.name, "type": obj.type}
    for obj in bpy.context.scene.objects
]
print("BLENDER_AGENT_SNAPSHOT:" + json.dumps(objects))
"""


def checked_text(result):
    """Handle MCP errors and Blender's success-flagged error strings."""
    message = "\n".join(
        item.text for item in result.content if item.type == "text"
    )
    if (
        getattr(result, "is_error", False)
        or getattr(result, "isError", False)
        or message.strip().lower().startswith(("error", "rejected"))
    ):
        raise RuntimeError(message or "MCP tool failed")
    return message


async def snapshot(session) -> dict[str, str]:
    """Get an untruncated name/type inventory, not a scene summary."""
    result = await session.call_tool(
        "execute_blender_code", arguments={"code": SNAPSHOT_CODE}
    )
    message = checked_text(result)
    payload = next(
        (line.split(SNAPSHOT_MARKER, 1)[1]
         for line in message.splitlines() if SNAPSHOT_MARKER in line),
        None,
    )
    if payload is None:
        raise RuntimeError("Missing snapshot marker in Blender response")
    try:
        objects = json.loads(payload)
        if not isinstance(objects, list):
            raise ValueError("Expected a list")
        inventory = {}
        for obj in objects:
            name, kind = obj["name"], obj["type"]
            if not isinstance(name, str) or not isinstance(kind, str):
                raise ValueError("Invalid object name or type")
            if name in inventory:
                raise ValueError("Duplicate object name")
            inventory[name] = kind
        return inventory
    except (ValueError, TypeError, KeyError) as error:
        raise RuntimeError("Invalid Blender snapshot") from error


def scene_delta(before: dict[str, str], after: dict[str, str]) -> dict:
    """Compare inventories; this does not detect mesh or transform edits."""
    return {
        "added": sorted(after.keys() - before.keys()),
        "removed": sorted(before.keys() - after.keys()),
        "type_changed": sorted(
            name for name in before.keys() & after.keys()
            if before[name] != after[name]
        ),
    }


async def capture_target(session, names: list[str], run_dir: Path) -> list[Path]:
    """Capture a fresh targeted angle sheet; never accept viewport fallback."""
    if not names:
        raise ValueError("At least one target is required")
    result = await session.call_tool(
        "look",
        arguments={
            "mode": "angles",
            "target": names,
            "views": ["front", "right", "top", "three_quarter"],
            "shading": "solid",
            "max_size": 1024,
        },
    )
    caption = checked_text(result)
    if "plain viewport" in caption.lower():
        raise RuntimeError("Targeted capture fell back to viewport: " + caption)

    images = []
    for item in result.content:
        if item.type != "image":
            continue
        mime = getattr(item, "mime_type", None) or getattr(item, "mimeType", None)
        extension = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}.get(mime)
        if extension is None:
            raise RuntimeError(f"Unexpected preview MIME type: {mime}")
        data = base64.b64decode(item.data, validate=True)
        if not data:
            raise RuntimeError("Empty preview image")
        images.append((extension, data))

    if not images:
        raise RuntimeError("Blender returned no preview image: " + caption)

    paths = []
    for index, (extension, data) in enumerate(images):
        path = run_dir / f"angles_{index}.{extension}"
        with path.open("xb") as file:
            file.write(data)
        paths.append(path)
    (run_dir / "caption.txt").write_text(caption, encoding="utf-8")
    return paths
