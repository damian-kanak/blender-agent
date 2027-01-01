"""Live demo static and runtime validation (Experiment 20A A5.1)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from blender_agent.development.coordination import _observe_criterion_independently
from blender_agent.development.live_demo_validation import (
    app_runtime_output_matches_literal,
    validate_app_py_prints_literal,
)
from blender_agent.development.specifications import DevelopmentError


def test_runtime_output_ignores_comments(tmp_path: Path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "app.py").write_text(
        "# Synthetic disposable demo source\n"
        "print('world')\n",
        encoding="utf-8",
    )
    assert app_runtime_output_matches_literal(tmp_path, literal="world")
    assert _observe_criterion_independently(tmp_path, "partial workflow ok") is True


def test_validate_accepts_single_print_literal_with_comments(tmp_path: Path):
    app_path = tmp_path / "app.py"
    app_path.write_text("# header\nprint('world')\n", encoding="utf-8")
    validate_app_py_prints_literal(app_path, literal="world")


def test_validate_rejects_extra_statements(tmp_path: Path):
    app_path = tmp_path / "app.py"
    app_path.write_text("print('world')\nimport os\n", encoding="utf-8")
    with pytest.raises(DevelopmentError, match="live_demo_app_must_only_print_literal"):
        validate_app_py_prints_literal(app_path, literal="world")


def test_validate_rejects_wrong_literal(tmp_path: Path):
    app_path = tmp_path / "app.py"
    app_path.write_text("print('hello')\n", encoding="utf-8")
    with pytest.raises(DevelopmentError, match="live_demo_app_unexpected_print_literal"):
        validate_app_py_prints_literal(app_path, literal="world")


def test_runtime_matches_subprocess(tmp_path: Path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "app.py").write_text("print('world')\n", encoding="utf-8")
    out = subprocess.check_output([sys.executable, "src/app.py"], cwd=tmp_path, text=True)
    assert out.strip() == "world"
    assert app_runtime_output_matches_literal(tmp_path, literal="world")