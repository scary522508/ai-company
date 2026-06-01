"""Checker 节点单元测试 — 只审查本轮执行的任务"""
import pytest
from unittest.mock import AsyncMock, patch, MagicMock


def _make_state(
    tasks=None,
    results=None,
    just_executed=None,
    iteration_count=0,
    workdir="/tmp/test",
):
    """构建测试用 state"""
    state = {
        "tasks": tasks or [],
        "results": results or {},
        "errors": {},
        "iteration_count": iteration_count,
        "_just_executed_tasks": just_executed or [],
        "workdir": workdir,
        "_db": None,
    }
    return state


from app.core.nodes.checker import checker_node


@pytest.mark.asyncio
async def test_only_checks_just_executed_tasks():
    """只审查 _just_executed_tasks 中的任务，跳过旧任务"""
    tasks = [
        {"name": "task_a", "role_key": "backend_dev", "description": "A"},
        {"name": "task_b", "role_key": "backend_dev", "description": "B"},
        {"name": "task_c", "role_key": "backend_dev", "description": "C"},
    ]
    results = {"task_a": "done_a" * 20, "task_b": "done_b" * 20, "task_c": "done_c" * 20}
    state = _make_state(tasks=tasks, results=results, just_executed=["task_c"])

    # checker_node is programmatic - no LLM call needed for tasks with short output
    # and no file markers (no written_files → pass via programmatic checks only)
    new_state = await checker_node(state)

    # task_a and task_b should remain in results (not in just_executed)
    assert "task_a" in new_state["results"]
    assert "task_b" in new_state["results"]
    assert "task_c" in new_state["results"]


@pytest.mark.asyncio
async def test_empty_just_executed_skips_all():
    """_just_executed_tasks 为空时，所有任务都跳过，不调用 LLM"""
    tasks = [{"name": "task_a", "role_key": "backend_dev", "description": "A"}]
    results = {"task_a": "done_a"}
    state = _make_state(tasks=tasks, results=results, just_executed=[])

    new_state = await checker_node(state)
    assert new_state["results"] == {"task_a": "done_a"}


@pytest.mark.asyncio
async def test_fail_triggers_reexecute():
    """程序化检查发现 critical 问题时，任务从 results 中移除，加入 errors"""
    tasks = [{"name": "task_a", "role_key": "backend_dev", "description": "A"}]
    # Empty result triggers empty_output critical issue
    results = {"task_a": ""}
    state = _make_state(tasks=tasks, results=results, just_executed=["task_a"])

    new_state = await checker_node(state)
    # Empty output → critical issue → FAIL → task removed from results, added to errors
    assert "task_a" not in new_state["results"]
    assert "task_a" in new_state["errors"]


@pytest.mark.asyncio
async def test_fail_max_iterations_keeps_result():
    """超过最大迭代次数时，FAIL 任务保留结果并附加审查意见"""
    tasks = [{"name": "task_a", "role_key": "backend_dev", "description": "A"}]
    results = {"task_a": ""}
    state = _make_state(tasks=tasks, results=results, just_executed=["task_a"], iteration_count=3)

    new_state = await checker_node(state)
    # At max iterations (>=3), FAIL keeps the result with review attached
    assert "task_a" in new_state["results"]


@pytest.mark.asyncio
async def test_no_api_key_defaults_pass():
    """无文件产出且非模拟模式时，任务直接通过程序化检查"""
    tasks = [{"name": "task_a", "role_key": "backend_dev", "description": "A"}]
    results = {"task_a": "done_a" * 20}
    state = _make_state(tasks=tasks, results=results, just_executed=["task_a"])

    new_state = await checker_node(state)
    assert "task_a" in new_state["results"]


@pytest.mark.asyncio
async def test_iteration_count_increments():
    """每次 checker 执行后 iteration_count 递增"""
    state = _make_state(tasks=[], results={}, just_executed=[], iteration_count=2)

    new_state = await checker_node(state)
    assert new_state["iteration_count"] == 3


class TestIsScaffoldingTask:
    """Tests for _is_scaffolding_task fix (P0-2)."""

    def test_senior_role_not_scaffolding(self):
        """backend_senior/frontend_senior roles alone should NOT be scaffolding."""
        from app.core.nodes.checker import _is_scaffolding_task
        task = {"name": "Implement Auth API", "role_key": "backend_senior"}
        assert not _is_scaffolding_task("Implement Auth API", task)

        task_fe = {"name": "Build Dashboard", "role_key": "frontend_senior"}
        assert not _is_scaffolding_task("Build Dashboard", task_fe)

    def test_explicit_is_scaffolding_flag(self):
        """_is_scaffolding=True should be recognized."""
        from app.core.nodes.checker import _is_scaffolding_task
        task = {"name": "Setup", "role_key": "backend_senior", "_is_scaffolding": True}
        assert _is_scaffolding_task("Setup", task)

    def test_bracket_prefix(self):
        """[基建] prefix should be recognized."""
        from app.core.nodes.checker import _is_scaffolding_task
        task = {"name": "[基建] Setup Project", "role_key": "backend_dev"}
        assert _is_scaffolding_task("[基建] Setup Project", task)

    def test_bugfix_excluded(self):
        """[Bug修复] tasks should not be scaffolding."""
        from app.core.nodes.checker import _is_scaffolding_task
        task = {"name": "[Bug修复] Fix API", "role_key": "backend_dev"}
        assert not _is_scaffolding_task("[Bug修复] Fix API", task)

    def test_regular_dev_not_scaffolding(self):
        """Regular backend_dev/frontend_dev tasks should not be scaffolding."""
        from app.core.nodes.checker import _is_scaffolding_task
        task = {"name": "Create Users API", "role_key": "backend_dev"}
        assert not _is_scaffolding_task("Create Users API", task)
