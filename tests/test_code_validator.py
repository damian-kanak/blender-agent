import pytest

from blender_agent.blender.code_validator import CodeValidator


def test_extracts_fenced_python():
    validator = CodeValidator()

    code = validator.prepare(
        "Here is the model:\n```python\nimport bpy\n```\n"
    )

    assert code == "import bpy"


def test_strips_whitespace_inside_fence():
    validator = CodeValidator()

    code = validator.prepare(
        "```python\n\n  import bpy\n\n```"
    )

    assert code == "import bpy"


def test_rejects_missing_fence():
    validator = CodeValidator()

    with pytest.raises(ValueError):
        validator.prepare("import bpy")


def test_rejects_unclosed_fence():
    validator = CodeValidator()

    with pytest.raises(ValueError):
        validator.prepare("```python\nimport bpy\n")


def test_rejects_invalid_syntax():
    validator = CodeValidator()

    with pytest.raises(SyntaxError):
        validator.prepare("```python\ndef (\n```")


def test_validate_syntax_accepts_valid_code():
    validator = CodeValidator()

    validator.validate_syntax("import bpy\nprint('ok')")
