"""Temporary isolated Blender scenes for modelling experiments."""
from __future__ import annotations

import json
from contextlib import asynccontextmanager

from blender_agent.blender.observation import checked_text


@asynccontextmanager
async def isolated_scene(session, name: str):
    code = f"""import bpy, json
windows = bpy.context.window_manager.windows
if len(windows) != 1 or bpy.context.mode != "OBJECT":
    raise ValueError("Use one Blender window in Object Mode")
window = windows[0]
previous = window.scene
if bpy.data.scenes.get({name!r}) is not None:
    raise ValueError("Scene name already exists")
wheel = bpy.data.scenes.new({name!r})
window.scene = wheel
print("WHEEL_SCENE:" + json.dumps([previous.session_uid, wheel.session_uid]))
"""
    text = checked_text(await session.call_tool("execute_blender_code", arguments={"code": code}))
    previous, current = json.loads(text.split("WHEEL_SCENE:", 1)[1])
    try:
        yield current
    finally:
        restore = f"""import bpy
windows = bpy.context.window_manager.windows
if len(windows) != 1 or windows[0].scene.session_uid != {current}:
    raise ValueError("Window or scene changed, refusing to switch")
previous = next(s for s in bpy.data.scenes if s.session_uid == {previous})
windows[0].scene = previous
print("WHEEL_RESTORED")
"""
        message = checked_text(await session.call_tool("execute_blender_code", arguments={"code": restore}))
        if not message.rstrip().endswith("WHEEL_RESTORED"):
            raise RuntimeError("Scene restoration not confirmed")