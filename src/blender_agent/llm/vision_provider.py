"""One Responses API request; no retries or automatic tool execution."""
from blender_agent.llm.vision import MODEL, REVIEW_SCHEMA, ImageInput, VisionResponse


class OpenAIVisionProvider:
    model = MODEL

    def __init__(self, api_key: str, *, client=None):
        if client is None:
            from openai import AsyncOpenAI
            client = AsyncOpenAI(api_key=api_key, max_retries=0, timeout=60.0)
        self.client = client

    async def generate(self, prompt: str, image: ImageInput, max_output_tokens: int):
        response = await self.client.responses.create(
            model=self.model,
            input=[{"role": "user", "content": [
                {"type": "input_text", "text": prompt},
                {"type": "input_image", "image_url": image.data_url, "detail": "high"},
            ]}],
            text={"format": {
                "type": "json_schema", "name": "visual_review",
                "strict": True, "schema": REVIEW_SCHEMA,
            }},
            reasoning={"effort": "low"},
            service_tier="default",
            max_output_tokens=max_output_tokens,
            store=False,
        )
        if response.usage is None:
            raise RuntimeError("Missing usage; reservation retained")
        return VisionResponse(
            text=response.output_text,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            status=response.status,
        )
