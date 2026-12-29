import asyncio
import base64
from types import SimpleNamespace

from blender_agent.blender.mcp_client import capture_scene


class FakeSession:

    def __init__(self, content):
        self.content = content
        self.calls = []

    async def call_tool(self, name, arguments=None):
        self.calls.append((name, arguments))
        return SimpleNamespace(content=self.content, is_error=False)


def test_saves_png_preview(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    image_bytes = b"png-bytes"
    session = FakeSession([
        SimpleNamespace(
            type="image",
            mime_type="image/png",
            data=base64.b64encode(image_bytes).decode()
        )
    ])

    asyncio.run(capture_scene(session))

    preview = tmp_path / "output" / "preview_0.png"

    assert preview.read_bytes() == image_bytes
    assert session.calls[0][0] == "look"
    assert session.calls[0][1]["mode"] == "angles"


def test_accepts_camel_case_mime_type(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    image_bytes = b"jpeg-bytes"
    content = SimpleNamespace(
        type="image",
        data=base64.b64encode(image_bytes).decode()
    )
    content.mimeType = "image/jpeg"

    session = FakeSession([content])

    asyncio.run(capture_scene(session))

    preview = tmp_path / "output" / "preview_0.jpg"

    assert preview.read_bytes() == image_bytes


def test_unknown_mime_type_uses_bin(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    image_bytes = b"raw-bytes"
    session = FakeSession([
        SimpleNamespace(
            type="image",
            mime_type="application/octet-stream",
            data=base64.b64encode(image_bytes).decode()
        )
    ])

    asyncio.run(capture_scene(session))

    preview = tmp_path / "output" / "preview_0.bin"

    assert preview.read_bytes() == image_bytes


def test_text_only_result_writes_no_image(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    session = FakeSession([
        SimpleNamespace(type="text", text="Tiles left to right")
    ])

    asyncio.run(capture_scene(session))

    output_dir = tmp_path / "output"

    assert output_dir.exists()
    assert list(output_dir.iterdir()) == []
