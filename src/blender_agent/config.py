from dotenv import dotenv_values


REQUIRED_FIELDS = [
    "OPENAI_API_KEY",
    "OPENAI_MODEL",
    "OPENAI_INPUT_RATE",
    "OPENAI_OUTPUT_RATE",
    "OPENAI_BUDGET_USD"
]

LEDGER_PATH = "data/openai_spending.db"
GENERATED_CODE_DIR = "output/generated"
PREVIEW_DIR = "output"


def load_config(path=".env"):

    config = dotenv_values(path)

    for field in REQUIRED_FIELDS:
        if not (config.get(field) or "").strip():
            raise ValueError(f"Missing configuration: {field}")

    return config
