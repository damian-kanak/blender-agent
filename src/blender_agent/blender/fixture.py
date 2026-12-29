"""Create an explicitly requested, uniquely named test fixture."""
from uuid import uuid4

from blender_agent.blender.observation import checked_text


async def create_tyre_fixture(session) -> str:
    name = "PerceptionTyre_" + uuid4().hex[:12]
    code = f"""import bpy
import math

if bpy.context.mode != "OBJECT":
    raise ValueError("Switch Blender to Object Mode before creating a fixture")
if bpy.data.objects.get({name!r}) is not None:
    raise ValueError("Fixture name already exists")

units = bpy.context.scene.unit_settings
scale = 1.0 if units.system == "NONE" else units.scale_length
if scale <= 0:
    raise ValueError("Invalid scene unit scale")
status = bpy.ops.mesh.primitive_torus_add(
    major_radius=0.24 / scale,
    minor_radius=0.06 / scale,
    rotation=(math.pi / 2, 0, 0),
    location=(2 / scale, 0, 0.30 / scale),
)
if "FINISHED" not in status:
    raise RuntimeError("Tyre creation did not finish")
bpy.context.object.name = {name!r}
print("FIXTURE_CREATED:" + bpy.context.object.name)
"""
    result = await session.call_tool("execute_blender_code", arguments={"code": code})
    message = checked_text(result)
    if not message.rstrip().endswith("FIXTURE_CREATED:" + name):
        raise RuntimeError("Blender did not confirm the expected fixture name")
    return name
