import ast
import re


class CodeValidator:

    def extract_python(self, response: str) -> str:

        match = re.search(
            r"```python\s*(.*?)```",
            response,
            re.DOTALL
        )

        if not match:
            raise ValueError(
                "No complete Python code block found"
            )

        return match.group(1).strip()

    def validate_syntax(self, code: str) -> None:

        ast.parse(code)

    def prepare(self, response: str) -> str:

        code = self.extract_python(response)

        self.validate_syntax(code)

        return code