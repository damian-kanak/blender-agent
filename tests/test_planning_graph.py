import pytest

from blender_agent.planning.task_graph import PlanningError, TaskSpec, validate_task_graph


def test_detects_missing_dependency():
    tasks = [
        TaskSpec("a", "component", "do a", dependencies=()),
        TaskSpec("b", "component", "do b", dependencies=("missing",)),
    ]
    with pytest.raises(PlanningError, match="missing_dependency"):
        validate_task_graph(tasks)


def test_detects_circular_dependency():
    tasks = [
        TaskSpec("a", "component", "a", dependencies=("b",)),
        TaskSpec("b", "component", "b", dependencies=("a",)),
    ]
    with pytest.raises(PlanningError, match="circular_dependency"):
        validate_task_graph(tasks)


def test_execution_order_respects_dependencies():
    tasks = [
        TaskSpec("tyre", "component", "", dependencies=()),
        TaskSpec("rim", "component", "", dependencies=()),
        TaskSpec("fit", "verification", "", dependencies=("tyre", "rim")),
        TaskSpec("hub", "component", "", dependencies=("rim", "fit")),
    ]
    order = [task.task_id for task in validate_task_graph(tasks)]
    assert order.index("tyre") < order.index("fit")
    assert order.index("rim") < order.index("fit")
    assert order.index("fit") < order.index("hub")