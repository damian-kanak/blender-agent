from blender_agent.llm.token_estimator import TokenEstimator


def main():

    estimator = TokenEstimator()

    prompts = [
        "Create a motorcycle wheel.",

        "Create a realistic motorcycle wheel "
        "with a rubber tyre, aluminium rim, "
        "five spokes and two brake discs.",

        """
import bpy

bpy.ops.mesh.primitive_torus_add(
    major_radius=0.3,
    minor_radius=0.06,
    location=(0, 0, 0.3)
)
bpy.context.object.name = "FrontTyre"
"""
    ]

    for prompt in prompts:

        print("\n--- PROMPT ---")
        print(prompt)

        print(f"Characters: {len(prompt)}")
        print(f"Raw tokens: {estimator.count(prompt)}")
        print(f"Estimated:  {estimator.estimate(prompt)}")


if __name__ == "__main__":
    main()