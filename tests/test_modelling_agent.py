import asyncio
import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from blender_agent import modelling_agent
from blender_agent.model_gateway import ModelResponse


VALID_CONFIG = {
    "OPENAI_API_KEY": "test-key",
    "OPENAI_MODEL": "test-model",
    "OPENAI_INPUT_RATE": "2.00",
    "OPENAI_OUTPUT_RATE": "10.00",
    "OPENAI_BUDGET_USD": "1.00"
}

VALID_RESPONSE = "```python\nimport bpy\n```"


class FakeContent:

    def __init__(self, text):
        self.type = "text"
        self.text = text


class FakeResult:

    def __init__(self, text, is_error=False):
        self.content = [FakeContent(text)]
        self.is_error = is_error


class FakeSession:

    def __init__(self, scene_result, execute_result):
        self.scene_result = scene_result
        self.execute_result = execute_result
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def initialize(self):
        return None

    async def call_tool(self, name, arguments=None):
        self.calls.append((name, arguments or {}))

        if name == "get_scene_info":
            return self.scene_result

        if name == "execute_blender_code":
            return self.execute_result

        raise AssertionError(f"Unexpected tool: {name}")


class FakeStdio:

    async def __aenter__(self):
        return (None, None)

    async def __aexit__(self, exc_type, exc, tb):
        return False


class FakeGateway:

    def __init__(self, response_text):
        self.response_text = response_text
        self.calls = []
        self.ledger = SimpleNamespace(
            totals=lambda: {"spent": 0, "reserved": 0}
        )

    async def generate(self, agent, prompt, max_output_tokens):
        self.calls.append({
            "agent": agent,
            "prompt": prompt,
            "max_output_tokens": max_output_tokens
        })
        return ModelResponse(
            text=self.response_text,
            input_tokens=10,
            output_tokens=20
        )


def patch_pipeline(
    monkeypatch,
    tmp_path,
    *,
    scene_text="Cube | mesh",
    scene_error=False,
    response_text=VALID_RESPONSE,
    execute_text="Code executed successfully",
    execute_error=False,
    approval="y"
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        modelling_agent,
        "dotenv_values",
        lambda path: VALID_CONFIG
    )
    monkeypatch.setattr(
        modelling_agent,
        "OpenAIProvider",
        lambda api_key, model: object()
    )
    monkeypatch.setattr(
        modelling_agent,
        "SpendingLedger",
        lambda path: object()
    )

    gateway = FakeGateway(response_text)
    monkeypatch.setattr(
        modelling_agent,
        "ModelGateway",
        lambda **kwargs: gateway
    )

    session = FakeSession(
        FakeResult(scene_text, is_error=scene_error),
        FakeResult(execute_text, is_error=execute_error)
    )
    monkeypatch.setattr(
        modelling_agent,
        "stdio_client",
        lambda server: FakeStdio()
    )
    monkeypatch.setattr(
        modelling_agent,
        "ClientSession",
        lambda read, write: session
    )

    capture = AsyncMock()
    monkeypatch.setattr(
        modelling_agent,
        "capture_scene",
        capture
    )
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt: approval
    )

    return session, gateway, capture


def execute_calls(session):
    return [
        arguments
        for name, arguments in session.calls
        if name == "execute_blender_code"
    ]


def test_happy_path_executes_and_captures(tmp_path, monkeypatch):
    session, gateway, capture = patch_pipeline(
        monkeypatch,
        tmp_path
    )

    asyncio.run(modelling_agent.main())

    assert len(gateway.calls) == 1
    assert execute_calls(session) == [{"code": "import bpy"}]
    capture.assert_awaited_once()

    generated = list((tmp_path / "output" / "generated").glob("model_*.py"))
    assert len(generated) == 1
    assert generated[0].read_text(encoding="utf-8") == "import bpy"


def test_approval_denied_skips_execution(tmp_path, monkeypatch):
    session, gateway, capture = patch_pipeline(
        monkeypatch,
        tmp_path,
        approval="n"
    )

    asyncio.run(modelling_agent.main())

    assert execute_calls(session) == []
    capture.assert_not_awaited()


def test_empty_approval_skips_execution(tmp_path, monkeypatch):
    session, gateway, capture = patch_pipeline(
        monkeypatch,
        tmp_path,
        approval=""
    )

    asyncio.run(modelling_agent.main())

    assert execute_calls(session) == []
    capture.assert_not_awaited()


def test_approval_accepts_uppercase_y(tmp_path, monkeypatch):
    session, gateway, capture = patch_pipeline(
        monkeypatch,
        tmp_path,
        approval="Y"
    )

    asyncio.run(modelling_agent.main())

    assert execute_calls(session) == [{"code": "import bpy"}]
    capture.assert_awaited_once()


def test_execution_error_flag_skips_preview(tmp_path, monkeypatch):
    session, gateway, capture = patch_pipeline(
        monkeypatch,
        tmp_path,
        execute_error=True
    )

    asyncio.run(modelling_agent.main())

    assert execute_calls(session) == [{"code": "import bpy"}]
    capture.assert_not_awaited()


def test_execution_error_text_skips_preview(tmp_path, monkeypatch):
    session, gateway, capture = patch_pipeline(
        monkeypatch,
        tmp_path,
        execute_text="Error: bpy failed"
    )

    asyncio.run(modelling_agent.main())

    capture.assert_not_awaited()


def test_invalid_model_code_skips_execution(tmp_path, monkeypatch):
    session, gateway, capture = patch_pipeline(
        monkeypatch,
        tmp_path,
        response_text="no fenced code here"
    )

    asyncio.run(modelling_agent.main())

    assert execute_calls(session) == []
    capture.assert_not_awaited()


def test_scene_inspection_failure_skips_model(tmp_path, monkeypatch):
    session, gateway, capture = patch_pipeline(
        monkeypatch,
        tmp_path,
        scene_text="Error: Blender unavailable",
        scene_error=True
    )

    asyncio.run(modelling_agent.main())

    assert gateway.calls == []
    assert execute_calls(session) == []
    capture.assert_not_awaited()


def test_run_uses_asyncio_run_when_no_loop(monkeypatch):
    called = {}

    def fake_run(coro):
        called["coro"] = coro
        coro.close()

    monkeypatch.setattr(modelling_agent.asyncio, "run", fake_run)

    modelling_agent.run()

    assert called["coro"].cr_code.co_name == "main"


def test_run_rejects_nested_event_loop():

    async def scenario():
        with pytest.raises(RuntimeError, match="already running"):
            modelling_agent.run()

    asyncio.run(scenario())


def test_main_does_not_call_asyncio_run():
    source = inspect.getsource(modelling_agent.main)

    assert "asyncio.run" not in source
