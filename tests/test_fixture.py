import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from blender_agent.blender.fixture import create_tyre_fixture


class FixtureTests(unittest.TestCase):
    def test_exact_fixture_confirmation(self):
        class Session:
            async def call_tool(self, name, arguments):
                self.name = name
                self.code = arguments["code"]
                return SimpleNamespace(is_error=False, content=[
                    SimpleNamespace(type="text", text="Code executed successfully: FIXTURE_CREATED:PerceptionTyre_123456789abc")
                ])
        session = Session()
        with patch("blender_agent.blender.fixture.uuid4", return_value=SimpleNamespace(hex="123456789abc" * 3)):
            name = asyncio.run(create_tyre_fixture(session))
        self.assertEqual(name, "PerceptionTyre_123456789abc")
        self.assertEqual(session.name, "execute_blender_code")
        self.assertIn('bpy.context.mode != "OBJECT"', session.code)
        self.assertIn("major_radius=0.24 / scale", session.code)
        compile(session.code, "<fixture>", "exec")

    def test_missing_confirmation_fails(self):
        class Session:
            async def call_tool(self, name, arguments):
                return SimpleNamespace(is_error=False, content=[
                    SimpleNamespace(type="text", text="Code executed successfully")
                ])
        with self.assertRaisesRegex(RuntimeError, "did not confirm"):
            asyncio.run(create_tyre_fixture(Session()))

    def test_blender_error_fails(self):
        class Session:
            async def call_tool(self, name, arguments):
                return SimpleNamespace(is_error=False, content=[
                    SimpleNamespace(type="text", text="Error: Blender unavailable")
                ])
        with self.assertRaisesRegex(RuntimeError, "Blender unavailable"):
            asyncio.run(create_tyre_fixture(Session()))
