import math
import tiktoken


class TokenEstimator:

    def __init__(
        self,
        encoding_name="o200k_base",
        safety_margin=0.20,
        overhead=100
    ):
        self.encoding = tiktoken.get_encoding(
            encoding_name
        )

        self.safety_margin = safety_margin
        self.overhead = overhead

    def count(self, text: str) -> int:

        return len(
            self.encoding.encode(
                text,
                disallowed_special=()
            )
        )

    def estimate(self, text: str) -> int:

        raw_tokens = self.count(text)

        return math.ceil(
            raw_tokens * (1 + self.safety_margin)
        ) + self.overhead