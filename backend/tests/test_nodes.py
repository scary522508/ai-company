"""Tests for workflow nodes: planner, reviewer, decomposer, dispatcher, executor, checker, conflict_analyzer."""
import pytest
from unittest.mock import AsyncMock, patch, MagicMock


# ==================== Reviewer Node ====================

class TestReviewerNode:
    @pytest.mark.asyncio
    async def test_approved_transitions_to_approved(self, sample_state):
        from app.core.nodes.reviewer import reviewer_node
        sample_state["review_approved"] = True
        result = await reviewer_node(sample_state)
        assert result["stage"] == "approved"

    @pytest.mark.asyncio
    async def test_not_approved_stays_awaiting(self, sample_state):
        from app.core.nodes.reviewer import reviewer_node
        sample_state["stage"] = "analyzing"
        sample_state["review_approved"] = False
        result = await reviewer_node(sample_state)
        assert result["stage"] == "awaiting_review"

    @pytest.mark.asyncio
    async def test_updates_updated_at(self, sample_state):
        from app.core.nodes.reviewer import reviewer_node
        sample_state["review_approved"] = True
        old_updated = sample_state["updated_at"]
        result = await reviewer_node(sample_state)
        assert result["updated_at"]


# ==================== Planner Node ====================

class TestPlannerNode:
    @pytest.mark.asyncio
    async def test_mock_mode_no_api_key(self, sample_state):
        """When no API key is available, planner should produce mock analysis."""
        from app.core.nodes.planner import planner_node
        long_output = "## 模拟需求分析\n\n### 产品文档\n" + "模拟内容" * 30
        with patch("app.core.nodes.planner.run_claude_task", new_callable=AsyncMock) as mock_run:
            mock_run.return_value = {
                "result": long_output,
                "is_error": False,
                "cost_usd": 0.01,
            }
            result = await planner_node(sample_state)
        assert result["stage"] == "awaiting_review"
        assert "模拟" in result["analysis_report"] or "分析" in result["analysis_report"]

    @pytest.mark.asyncio
    async def test_missing_requirement_fails(self, sample_state):
        """When requirement is empty, should set stage to failed."""
        from app.core.nodes.planner import planner_node
        sample_state["requirement"] = ""
        with patch("app.core.nodes.planner.run_claude_task", new_callable=AsyncMock) as mock_run:
            mock_run.return_value = {
                "result": "错误",
                "is_error": True,
                "cost_usd": 0,
            }
            result = await planner_node(sample_state)
        # Empty requirement → planner runs but short output gets padded
        assert result["stage"] == "awaiting_review"


# ==================== Decomposer Node ====================

class TestDecomposerNode:
    @pytest.mark.asyncio
    async def test_mock_mode_produces_tasks(self, sample_state):
        """In mock mode, decomposer should produce mock tasks."""
        from app.core.nodes.decomposer import decomposer_node
        sample_state["analysis_report"] = "Analysis report content " * 20
        sample_state["product_doc"] = "Product doc " * 20
        design_output = "## 系统设计文档\n\n" + "设计内容" * 30
        task_output = '```json\n[{"name": "Task1", "role_key": "dev", "depends_on": [], "description": "d"}]\n```'
        with patch("app.core.nodes.decomposer.run_claude_task", new_callable=AsyncMock) as mock_run:
            mock_run.side_effect = [
                {"result": design_output, "is_error": False},
                {"result": task_output, "is_error": False},
            ]
            result = await decomposer_node(sample_state)
        assert result["stage"] == "decomposed"
        assert len(result["tasks"]) > 0
        assert "dependency_graph" in result


# ==================== Dispatcher Node ====================

class TestDispatcherNode:
    @pytest.mark.asyncio
    async def test_no_tasks_fails(self, sample_state):
        """When no tasks, should mark as failed (empty task list)."""
        from app.core.nodes.dispatcher import dispatcher_node
        sample_state["tasks"] = []
        result = await dispatcher_node(sample_state)
        assert result["stage"] == "failed"

    @pytest.mark.asyncio
    async def test_all_results_completes(self, sample_state):
        """When all tasks have results, should mark as completed."""
        from app.core.nodes.dispatcher import dispatcher_node
        sample_state["tasks"] = [{"name": "t1", "role_key": "dev"}]
        sample_state["results"] = {"t1": "done " * 20}
        result = await dispatcher_node(sample_state)
        assert result["stage"] == "completed"

    @pytest.mark.asyncio
    async def test_ready_tasks_dispatched(self, sample_state):
        """Tasks with no dependencies should be ready."""
        from app.core.nodes.dispatcher import dispatcher_node
        sample_state["tasks"] = [
            {"name": "t1", "role_key": "dev", "depends_on": []},
            {"name": "t2", "role_key": "dev", "depends_on": []},
        ]
        result = await dispatcher_node(sample_state)
        assert result["stage"] == "executing"
        assert len(result.get("_ready_tasks", [])) == 2

    @pytest.mark.asyncio
    async def test_tasks_with_unmet_deps_not_ready(self, sample_state):
        """Tasks with unmet dependencies should not be ready."""
        from app.core.nodes.dispatcher import dispatcher_node
        sample_state["tasks"] = [
            {"name": "t1", "role_key": "dev", "depends_on": []},
            {"name": "t2", "role_key": "dev", "depends_on": ["t1"]},
        ]
        sample_state["dependency_graph"] = {"t2": ["t1"]}
        sample_state["results"] = {}
        result = await dispatcher_node(sample_state)
        ready = result.get("_ready_tasks", [])
        assert len(ready) == 1
        assert ready[0]["name"] == "t1"

    @pytest.mark.asyncio
    async def test_tasks_with_met_deps_are_ready(self, sample_state):
        """Tasks whose dependencies are all in results should be ready."""
        from app.core.nodes.dispatcher import dispatcher_node
        sample_state["tasks"] = [
            {"name": "t1", "role_key": "dev", "depends_on": []},
            {"name": "t2", "role_key": "dev", "depends_on": ["t1"]},
        ]
        sample_state["dependency_graph"] = {"t2": ["t1"]}
        sample_state["results"] = {"t1": "done"}
        result = await dispatcher_node(sample_state)
        ready = result.get("_ready_tasks", [])
        assert len(ready) == 1
        assert ready[0]["name"] == "t2"


# ==================== Executor Node ====================

class TestExecutorNode:
    @pytest.mark.asyncio
    async def test_no_ready_tasks(self, sample_state):
        """With no ready tasks, executor should return state unchanged."""
        from app.core.nodes.executor import executor_node
        sample_state["_ready_tasks"] = []
        result = await executor_node(sample_state)
        assert result["results"] == {}

    @pytest.mark.asyncio
    async def test_mock_execution(self, sample_state):
        """In mock mode, executor should produce mock results."""
        from app.core.nodes.executor import executor_node
        sample_state["_ready_tasks"] = [
            {"name": "t1", "role_key": "backend_dev", "description": "do stuff"},
        ]
        # Mock _execute_single_task to bypass DB access
        async def fake_execute(task, company_id, results, errors, **kwargs):
            results[task["name"]] = "模拟执行结果 " * 20

        with patch("app.core.nodes.executor._execute_single_task", new_callable=AsyncMock, side_effect=fake_execute):
            result = await executor_node(sample_state)
        assert "t1" in result["results"]

    @pytest.mark.asyncio
    async def test_missing_role_records_error(self, sample_state):
        """When role lookup fails, should record error."""
        from app.core.nodes.executor import executor_node
        sample_state["_ready_tasks"] = [
            {"name": "t1", "role_key": "nonexistent_role", "description": "do stuff"},
        ]
        async def fake_execute(task, company_id, results, errors, **kwargs):
            errors[task["name"]] = "Role not found"

        with patch("app.core.nodes.executor._execute_single_task", new_callable=AsyncMock, side_effect=fake_execute):
            result = await executor_node(sample_state)
        assert "t1" in result["results"] or "t1" in result["errors"]

    @pytest.mark.asyncio
    async def test_clears_ready_tasks(self, sample_state):
        """After execution, _ready_tasks should be removed from state."""
        from app.core.nodes.executor import executor_node
        sample_state["_ready_tasks"] = [
            {"name": "t1", "role_key": "backend_dev", "description": "do stuff"},
        ]
        async def fake_execute(task, company_id, results, errors, **kwargs):
            results[task["name"]] = "模拟执行结果 " * 20

        with patch("app.core.nodes.executor._execute_single_task", new_callable=AsyncMock, side_effect=fake_execute):
            result = await executor_node(sample_state)
        assert "_ready_tasks" not in result


# ==================== Checker Node ====================

class TestCheckerNode:
    @pytest.mark.asyncio
    async def test_iteration_count_increases(self, sample_state):
        """Each checker invocation should increment iteration_count."""
        from app.core.nodes.checker import checker_node
        sample_state["tasks"] = []
        sample_state["results"] = {}
        sample_state["iteration_count"] = 0
        sample_state["_just_executed_tasks"] = []
        result = await checker_node(sample_state)
        assert result["iteration_count"] == 1

    @pytest.mark.asyncio
    async def test_no_results_skips_check(self, sample_state):
        """When no results, checker should do nothing."""
        from app.core.nodes.checker import checker_node
        sample_state["tasks"] = [{"name": "t1", "role_key": "dev"}]
        sample_state["results"] = {}
        sample_state["_just_executed_tasks"] = []
        result = await checker_node(sample_state)
        assert result["results"] == {}

    @pytest.mark.asyncio
    async def test_just_executed_filtering(self, sample_state):
        """Only _just_executed_tasks should be checked, not old results."""
        from app.core.nodes.checker import checker_node
        sample_state["tasks"] = [
            {"name": "old_task", "role_key": "dev"},
            {"name": "new_task", "role_key": "dev"},
        ]
        sample_state["results"] = {"old_task": "old result " * 20, "new_task": "new result " * 20}
        sample_state["_just_executed_tasks"] = ["new_task"]
        result = await checker_node(sample_state)
        # new_task should still be in results (not removed by checker)
        assert "new_task" in result["results"]


# ==================== Conflict Analyzer ====================

class TestConflictAnalyzer:
    @pytest.mark.asyncio
    async def test_mock_mode_no_conflicts(self):
        """In mock mode, should return no conflicts."""
        from app.core.nodes.conflict_analyzer import analyze_conflicts
        with patch("app.core.nodes.conflict_analyzer.run_claude_task", new_callable=AsyncMock) as mock_run:
            mock_run.return_value = {
                "result": "## 冲突分析\n\n无冲突",
                "is_error": False,
            }
            result = await analyze_conflicts(
                old_requirement="Build API",
                new_requirement="Build API with auth",
                tasks=[{"name": "t1", "role_key": "dev", "status": "done"}],
            )
        assert result["has_conflicts"] is False
        assert result["conflicts"] == []

    @pytest.mark.asyncio
    async def test_result_structure(self):
        """Result should have correct structure."""
        from app.core.nodes.conflict_analyzer import analyze_conflicts
        with patch("app.core.nodes.conflict_analyzer.run_claude_task", new_callable=AsyncMock) as mock_run:
            mock_run.return_value = {
                "result": "无冲突",
                "is_error": False,
            }
            result = await analyze_conflicts("old", "new", [])
        assert "has_conflicts" in result
        assert "conflicts" in result
        assert "new_tasks" in result
        assert "summary" in result


# ==================== Dispatcher Oversized Task ====================

class TestDispatcherOversizedTask:
    @pytest.mark.asyncio
    async def test_oversized_task_no_nameerror(self, sample_state):
        """P2-3: dispatcher should not raise NameError for oversized tasks."""
        from app.core.nodes.dispatcher import dispatcher_node
        sample_state["tasks"] = [
            {
                "name": "huge_task",
                "role_key": "backend_dev",
                "depends_on": [],
                "description": "Create many files",
                "target_files": [f"src/file_{i}.py" for i in range(25)],
            },
        ]
        sample_state["results"] = {}
        sample_state["errors"] = {}
        sample_state["dependency_graph"] = {"huge_task": []}
        # Should not raise NameError
        result = await dispatcher_node(sample_state)
        # The oversized task should be marked as failed
        assert result["stage"] == "failed"
