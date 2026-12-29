from blender_agent.llm.gateway import ModelResponse
from blender_agent.llm.token_estimator import TokenEstimator


class MockProvider:

    def __init__(self):
        self.calls = 0
        self.estimator = TokenEstimator()

    async def generate(
        self,
        prompt: str,
        max_output_tokens: int
    ) -> ModelResponse:

        self.calls += 1

        return ModelResponse(
            text=f"Simulated response to: {prompt}",
            input_tokens=self.estimator.count(prompt),
            output_tokens=min(800, max_output_tokens)
        )