from openai import AsyncOpenAI

from blender_agent.model_gateway import ModelResponse


class OpenAIProvider:

    def __init__(self, api_key: str, model: str):

        self.model = model

        self.client = AsyncOpenAI(
            api_key=api_key,
            max_retries=0,
            timeout=60.0
        )

    async def generate(
        self,
        prompt: str,
        max_output_tokens: int
    ) -> ModelResponse:

        response = await self.client.responses.create(
            model=self.model,
            input=prompt,
            max_output_tokens=max_output_tokens,
            store=False
        )

        print(f"Response status: {response.status}")
        print(f"Incomplete details: {response.incomplete_details}")

        if response.usage is not None:
            print(
                f"Output token details: "
                f"{response.usage.output_tokens_details}"
            )

        if response.usage is None:
            raise RuntimeError(
                "Provider did not return token usage"
            )

        return ModelResponse(
            text=response.output_text,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens
        )