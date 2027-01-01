"""Static checks for the live intelligent-implementer disposable demo."""
from __future__ import annotations

import ast
from pathlib import Path

from blender_agent.development.specifications import DevelopmentError

_LIVE_DEMO_APP_PATH = Path("src/app.py")


def validate_app_py_prints_literal(app_path: Path, *, literal: str) -> None:
    """Require app.py to contain only a single print of the expected string literal."""
    if not isinstance(literal, str) or not literal:
        raise DevelopmentError("invalid_print_literal")
    try:
        source = app_path.read_text(encoding="utf-8")
    except OSError as error:
        raise DevelopmentError("live_demo_app_missing") from error
    try:
        tree = ast.parse(source, filename=str(app_path))
    except SyntaxError as error:
        raise DevelopmentError("live_demo_app_syntax_error") from error

    executable = [node for node in tree.body if not isinstance(node, ast.Pass)]

    if len(executable) != 1:
        raise DevelopmentError("live_demo_app_must_only_print_literal")
    statement = executable[0]
    if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
        raise DevelopmentError("live_demo_app_must_only_print_literal")
    call = statement.value
    if not isinstance(call.func, ast.Name) or call.func.id != "print":
        raise DevelopmentError("live_demo_app_must_only_print_literal")
    if len(call.args) != 1 or call.keywords:
        raise DevelopmentError("live_demo_app_must_only_print_literal")
    argument = call.args[0]
    if not isinstance(argument, ast.Constant) or argument.value != literal:
        raise DevelopmentError("live_demo_app_unexpected_print_literal")
    if type(argument.value) is not str:
        raise DevelopmentError("live_demo_app_unexpected_print_literal")


def app_runtime_output_matches_literal(repo_root: Path, *, literal: str) -> bool:
    """Run src/app.py and compare stdout to the expected literal (comments in source allowed)."""
    import subprocess
    import sys

    try:
        output = subprocess.check_output(
            [sys.executable, str(_LIVE_DEMO_APP_PATH)],
            cwd=repo_root,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return False
    return output.strip() == literal