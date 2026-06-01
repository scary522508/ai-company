"""Tests for core.graph WorkflowEngine."""
import asyncio
import pytest
from unittest.mock import AsyncMock, patch, MagicMock


class TestWorkflowEngine:
    def setup_method(self):
        from app.core.graph import WorkflowEngine
        self.engine = WorkflowEngine()

    @pytest.mark.asyncio
    async def test_cancel_sets_event(self):
        self.engine.cancel()
        assert self.engine._cancel_event.is_set()

    @pytest.mark.asyncio
    async def test_notify_callback(self):
        from app.core.graph import WorkflowEngine
        states = []
        engine = WorkflowEngine(on_stage_change=lambda s: states.append(s))
        state = {"stage": "test", "company_id": "1", "requirement": "req"}
        engine._notify(state)
        assert len(states) == 1
        assert states[0]["stage"] == "test"

    @pytest.mark.asyncio
    async def test_notify_error_does_not_crash(self):
        from app.core.graph import WorkflowEngine
        engine = WorkflowEngine(on_stage_change=lambda s: (_ for _ in ()).throw(Exception("boom")))
        state = {"stage": "test", "company_id": "1", "requirement": "req"}
        engine._notify(state)

    @pytest.mark.asyncio
    async def test_log_callback(self):
        from app.core.graph import WorkflowEngine
        messages = []
        engine = WorkflowEngine(on_log=lambda m: messages.append(m))
        engine._log("test message")
        assert "test message" in messages

    @pytest.mark.asyncio
    async def test_run_mock_mode_full_flow(self):
        """Full workflow from idle to awaiting_review in mock mode."""
        from app.core.graph import WorkflowEngine
        from app.core.state import create_initial_state
        engine = WorkflowEngine()

        mock_db = AsyncMock()

        # Build a mock planner result that mimics what planner_node returns in mock mode
        def mock_planner(state):
            from datetime import datetime
            state["analysis_report"] = f"## 需求分析报告（模拟）\n\n**项目需求**: {state['requirement']}"
            state["product_doc"] = "## 产品文档（模拟）\n\n基于需求分析..."
            state["stage"] = "awaiting_review"
            state["updated_at"] = datetime.utcnow().isoformat()
            return state

        mock_planner_async = AsyncMock(side_effect=mock_planner)

        with patch("app.core.graph.planner_node", mock_planner_async), \
             patch("app.database.async_session") as mock_session:
            mock_session.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            mock_session.return_value.__aexit__ = AsyncMock(return_value=False)

            result = await engine.run("1", "Build an API")
            assert result["stage"] == "awaiting_review"
            assert "模拟" in result["analysis_report"]

    @pytest.mark.asyncio
    async def test_run_approved_mode(self):
        """Starting with review_approved should decompose + execute to completed."""
        from app.core.graph import WorkflowEngine
        from app.core.state import TimingTracker
        engine = WorkflowEngine()

        mock_db = AsyncMock()
        timing = TimingTracker()

        def make_base(stage="executing", **extra):
            return {
                "company_id": "1", "requirement": "r", "stage": stage,
                "tasks": [{"name": "t1", "role_key": "dev", "depends_on": [], "description": "d"}],
                "dependency_graph": {"t1": []}, "results": {}, "errors": {},
                "workdir": "", "created_at": "", "updated_at": "",
                "_timing": timing,
                **extra,
            }

        mock_decomposer = AsyncMock(return_value=make_base("decomposed"))
        mock_dispatcher = AsyncMock(return_value=make_base(
            "executing", _ready_tasks=[{"name": "t1", "role_key": "dev", "description": "d"}],
        ))
        mock_executor = AsyncMock(return_value=make_base("executing", results={"t1": "done"}))
        mock_checker = AsyncMock(return_value=make_base(
            "executing", results={"t1": "done"}, iteration_count=1,
        ))

        with patch("app.core.graph.decomposer_node", mock_decomposer), \
             patch("app.core.graph.dispatcher_node", mock_dispatcher), \
             patch("app.core.graph.executor_node", mock_executor), \
             patch("app.core.graph.checker_node", mock_checker), \
             patch("app.database.async_session") as mock_session:
            mock_session.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            mock_session.return_value.__aexit__ = AsyncMock(return_value=False)

            result = await engine.run("1", "r", review_approved=True, analysis_report="r", product_doc="d")
            assert result["stage"] == "completed"

    @pytest.mark.asyncio
    async def test_cancel_during_run(self):
        """Cancelling should set stage to cancelled."""
        from app.core.graph import WorkflowEngine
        engine = WorkflowEngine()

        mock_db = AsyncMock()

        async def slow_planner(state):
            from datetime import datetime
            await asyncio.sleep(0.5)  # Give cancel time to fire
            state["stage"] = "awaiting_review"
            state["updated_at"] = datetime.utcnow().isoformat()
            return state

        mock_planner = AsyncMock(side_effect=slow_planner)

        with patch("app.core.graph.planner_node", mock_planner), \
             patch("app.database.async_session") as mock_session:
            mock_session.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            mock_session.return_value.__aexit__ = AsyncMock(return_value=False)

            async def cancel_soon():
                await asyncio.sleep(0)
                engine.cancel()

            asyncio.create_task(cancel_soon())
            result = await engine.run("1", "Build API")
            assert result["stage"] == "cancelled"

    @pytest.mark.asyncio
    async def test_resume(self):
        state = {"company_id": "1", "requirement": "Build API", "workdir": "", "analysis_report": "", "product_doc": ""}
        with patch.object(self.engine, "run", new_callable=AsyncMock) as mock_run:
            mock_run.return_value = state
            await self.engine.resume(state)
            mock_run.assert_called_once_with(
                "1", "Build API",
                review_approved=True,
                analysis_report="",
                product_doc="",
                workdir="",
            )

    @pytest.mark.asyncio
    async def test_run_records_timing(self):
        """Verify timing tracker is populated during workflow run."""
        from app.core.graph import WorkflowEngine
        from app.core.state import create_initial_state
        engine = WorkflowEngine()

        mock_db = AsyncMock()

        def mock_planner(state):
            from datetime import datetime
            state["analysis_report"] = "report"
            state["product_doc"] = "## 产品文档\ndoc"
            state["stage"] = "awaiting_review"
            state["updated_at"] = datetime.now().isoformat()
            return state

        mock_planner_async = AsyncMock(side_effect=mock_planner)

        with patch("app.core.graph.planner_node", mock_planner_async), \
             patch("app.database.async_session") as mock_session:
            mock_session.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            mock_session.return_value.__aexit__ = AsyncMock(return_value=False)

            result = await engine.run("1", "Build API")
            assert result["stage"] == "awaiting_review"
            timing = result["_timing"]
            summary = timing.summary()
            assert "planner" in summary["nodes"]
            assert summary["total_ms"] >= 0

    @pytest.mark.asyncio
    async def test_run_approved_records_all_node_timings(self):
        """Full approved flow should record decomposer, dispatcher, executor, checker timings."""
        from app.core.graph import WorkflowEngine
        engine = WorkflowEngine()

        mock_db = AsyncMock()

        def make_state(stage="executing", extra=None):
            s = {
                "company_id": "1", "requirement": "r", "stage": stage,
                "tasks": [{"name": "t1", "role_key": "backend_dev", "depends_on": [], "description": "d"}],
                "dependency_graph": {"t1": []}, "results": {}, "errors": {},
                "workdir": "", "created_at": "", "updated_at": "",
                "_timing": __import__("app.core.state", fromlist=["TimingTracker"]).TimingTracker(),
            }
            if extra:
                s.update(extra)
            return s

        mock_decomposer = AsyncMock(side_effect=lambda s: {**make_state("decomposed"), "_timing": s["_timing"]})
        mock_dispatcher = AsyncMock(side_effect=lambda s: {
            **make_state("executing", {"_ready_tasks": [{"name": "t1", "role_key": "backend_dev", "description": "d"}]}),
            "_timing": s["_timing"],
        })
        mock_executor = AsyncMock(side_effect=lambda s: {
            **make_state("executing", {"results": {"t1": "done"}}),
            "_timing": s["_timing"],
        })
        mock_checker = AsyncMock(side_effect=lambda s: {
            **make_state("executing", {"results": {"t1": "done"}}),
            "_timing": s["_timing"],
        })

        with patch("app.core.graph.decomposer_node", mock_decomposer), \
             patch("app.core.graph.dispatcher_node", mock_dispatcher), \
             patch("app.core.graph.executor_node", mock_executor), \
             patch("app.core.graph.checker_node", mock_checker), \
             patch("app.database.async_session") as mock_session:
            mock_session.return_value.__aenter__ = AsyncMock(return_value=mock_db)
            mock_session.return_value.__aexit__ = AsyncMock(return_value=False)

            result = await engine.run("1", "r", review_approved=True, analysis_report="r", product_doc="d")
            assert result["stage"] == "completed"
            timing = result["_timing"]
            summary = timing.summary()
            assert "decomposer" in summary["nodes"]
            assert "dispatcher" in summary["nodes"]
            assert "executor" in summary["nodes"]
            assert "checker" in summary["nodes"]

    @pytest.mark.asyncio
    async def test_notify_timing_fire_and_forget(self):
        """_notify_timing should not crash or block."""
        from app.core.graph import WorkflowEngine
        engine = WorkflowEngine()
        state = {"company_id": "1", "requirement": "r", "stage": "idle"}
        # Should not raise
        engine._notify_timing(state, "planner", 100, 0)
        # Give the fire-and-forget a moment
        await asyncio.sleep(0.1)
