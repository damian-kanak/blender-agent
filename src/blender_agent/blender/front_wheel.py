"""Experiment 19A hub and brake-disc components for hierarchical planning."""
import math

from blender_agent.blender.experimental_tyre import Dimensions
from blender_agent.blender.geometry import TyreSpec
from blender_agent.blender.wheel import WheelPart

HUB_INSTRUCTION = (
    "Create a front wheel hub, 0.12 m outside diameter, 0.08 m width along Y, "
    "centred on the rim bore at (2, 0, 0.30) m."
)

BRAKE_DISCS_INSTRUCTION = (
    "Add two brake discs on the hub, each 0.28 m diameter and 0.005 m thick, "
    "offset along the axle."
)


class HubDimensions(Dimensions):
    diameter_range = (0.08, 0.18)
    width_range = (0.05, 0.12)


class HubScene(WheelPart):
    spec = TyreSpec(extents_m=(0.12, 0.08, 0.12))
    dimension_type = HubDimensions
    initial_proposal = HubDimensions(0.12, 0.08)
    profile = ((0.06, -0.04), (0.06, 0.04))


def simulated_brake_discs(inventory, hub_target, owner_prefix):
    """Register two brake disc meshes in offline simulation inventory."""
    left = f"{owner_prefix}_brake_disc_left"
    right = f"{owner_prefix}_brake_disc_right"
    if left in inventory or right in inventory:
        raise RuntimeError("Brake disc targets already exist")
    inventory[left] = "MESH"
    inventory[right] = "MESH"
    return {
        "status": "success",
        "targets": [left, right],
        "mounted_on": hub_target,
        "disc_count": 2,
        "verification": {"disc_count": True, "mounted_on_hub": True},
    }