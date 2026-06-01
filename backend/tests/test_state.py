"""Tests for core.state module."""
import asyncio
import time
import pytest
from app.core.state import CompanyState, create_initial_state, TimingTracker, TokenTracker, CodeProfiler


class TestCreateInitialState:
    def test_creates_state_with_defaults(self):
        state = create_initial_state(
            company_id="123",
            requirement="Build something",
        )
        assert state["company_id"] == "123"
        assert state["requirement"] == "Build something"
        assert state["stage"] == "idle"
        assert state["analysis_report"] == ""
        assert state["product_doc"] == ""
        assert state["tasks"] == []
        assert state["dependency_graph"] == {}
        assert state["agent_assignments"] == {}
        assert state["review_approved"] is False
        assert state["results"] == {}
        assert state["errors"] == {}
        assert state["workdir"] == ""

    def test_workdir_set(self):
        state = create_initial_state("123", "req", workdir="/path/to/project")
        assert state["workdir"] == "/path/to/project"

    def test_created_at_and_updated_at_set(self):
        state = create_initial_state("123", "req")
        assert state["created_at"]
        assert state["updated_at"]
        assert "T" in state["created_at"]  # ISO format

    def test_is_typed_dict(self):
        state = create_initial_state("123", "req")
        # Should be a dict-like object
        assert isinstance(state, dict)
        # Should support typed dict operations
        state["stage"] = "analyzing"
        assert state["stage"] == "analyzing"

    def test_company_state_allows_partial(self):
        state: CompanyState = {}
        state["company_id"] = "456"
        assert state["company_id"] == "456"


class TestTimingTracker:
    def test_start_and_end_single(self):
        t = TimingTracker()
        t.start_node("planner", 0)
        time.sleep(0.05)
        duration = t.end_node("planner", 0)
        assert duration is not None
        assert duration >= 40  # at least 40ms
        assert duration < 5000  # sanity cap

    def test_end_without_start_returns_none(self):
        t = TimingTracker()
        assert t.end_node("planner", 0) is None

    def test_multiple_nodes(self):
        t = TimingTracker()
        t.start_node("planner", 0)
        time.sleep(0.01)
        t.end_node("planner", 0)
        t.start_node("decomposer", 1)
        time.sleep(0.01)
        t.end_node("decomposer", 1)
        summary = t.summary()
        assert "planner" in summary["nodes"]
        assert "decomposer" in summary["nodes"]
        assert summary["total_ms"] > 0

    def test_same_node_multiple_iterations(self):
        t = TimingTracker()
        t.start_node("executor", 0)
        t.end_node("executor", 0)
        t.start_node("executor", 1)
        t.end_node("executor", 1)
        summary = t.summary()
        # executor appears twice but should be aggregated
        assert summary["nodes"]["executor"] >= 0
        assert summary["total_ms"] >= 0

    def test_summary_empty(self):
        t = TimingTracker()
        summary = t.summary()
        assert summary["nodes"] == {}
        assert summary["total_ms"] == 0

    def test_task_names_tracked(self):
        t = TimingTracker()
        t.start_node("executor", 0, task_names=["任务A", "任务B"])
        t.end_node("executor", 0)
        entry = t.entries[0]
        assert entry["task_names"] == ["任务A", "任务B"]
        assert entry["duration_ms"] is not None

    def test_end_matches_iteration(self):
        """end_node should match both node name and iteration."""
        t = TimingTracker()
        t.start_node("executor", 0)
        t.start_node("executor", 1)
        duration = t.end_node("executor", 1)  # end iteration 1 first
        assert duration is not None
        # iteration 0 still open (no end key)
        assert "end" not in t.entries[0]


class TestStateIncludesTiming:
    def test_initial_state_has_timing(self):
        state = create_initial_state("1", "test")
        assert "_timing" in state
        assert isinstance(state["_timing"], TimingTracker)

    def test_timing_is_independent_per_state(self):
        s1 = create_initial_state("1", "a")
        s2 = create_initial_state("2", "b")
        s1["_timing"].start_node("planner", 0)
        time.sleep(0.05)
        s1["_timing"].end_node("planner", 0)
        assert s1["_timing"].summary()["total_ms"] > 0
        assert s2["_timing"].summary()["total_ms"] == 0


class TestTokenTracker:
    def test_add_usage_single(self):
        t = TokenTracker()
        t.add_usage("planner", {"input_tokens": 100, "output_tokens": 50, "total_tokens": 150})
        summary = t.summary()
        assert summary["nodes"]["planner"]["input_tokens"] == 100
        assert summary["nodes"]["planner"]["output_tokens"] == 50
        assert summary["nodes"]["planner"]["total_tokens"] == 150
        assert summary["nodes"]["planner"]["llm_calls"] == 1

    def test_add_usage_aggregates(self):
        t = TokenTracker()
        t.add_usage("planner", {"input_tokens": 100, "output_tokens": 50, "total_tokens": 150})
        t.add_usage("planner", {"input_tokens": 200, "output_tokens": 100, "total_tokens": 300})
        summary = t.summary()
        assert summary["nodes"]["planner"]["input_tokens"] == 300
        assert summary["nodes"]["planner"]["output_tokens"] == 150
        assert summary["nodes"]["planner"]["total_tokens"] == 450
        assert summary["nodes"]["planner"]["llm_calls"] == 2

    def test_add_usage_multiple_nodes(self):
        t = TokenTracker()
        t.add_usage("planner", {"input_tokens": 100, "output_tokens": 50, "total_tokens": 150})
        t.add_usage("executor/DB", {"input_tokens": 500, "output_tokens": 300, "total_tokens": 800})
        summary = t.summary()
        assert "planner" in summary["nodes"]
        assert "executor/DB" in summary["nodes"]
        assert summary["total_tokens"] == 950
        assert summary["total_input_tokens"] == 600
        assert summary["total_output_tokens"] == 350
        assert summary["total_llm_calls"] == 2

    def test_add_usage_missing_keys_default_zero(self):
        t = TokenTracker()
        t.add_usage("planner", {})
        summary = t.summary()
        assert summary["nodes"]["planner"]["input_tokens"] == 0
        assert summary["nodes"]["planner"]["output_tokens"] == 0
        assert summary["nodes"]["planner"]["total_tokens"] == 0
        assert summary["nodes"]["planner"]["llm_calls"] == 1

    def test_add_usage_none_values_default_zero(self):
        t = TokenTracker()
        t.add_usage("planner", {"input_tokens": None, "output_tokens": None, "total_tokens": None})
        summary = t.summary()
        assert summary["nodes"]["planner"]["input_tokens"] == 0

    def test_summary_empty(self):
        t = TokenTracker()
        summary = t.summary()
        assert summary["nodes"] == {}
        assert summary["total_tokens"] == 0
        assert summary["total_llm_calls"] == 0


class TestStateIncludesTokenTracker:
    def test_initial_state_has_token_tracker(self):
        state = create_initial_state("1", "test")
        assert "_token_tracker" in state
        assert isinstance(state["_token_tracker"], TokenTracker)

    def test_token_tracker_independent_per_state(self):
        s1 = create_initial_state("1", "a")
        s2 = create_initial_state("2", "b")
        s1["_token_tracker"].add_usage("planner", {"input_tokens": 100, "total_tokens": 100})
        assert s1["_token_tracker"].summary()["total_tokens"] == 100
        assert s2["_token_tracker"].summary()["total_tokens"] == 0


class TestCodeProfiler:
    def test_profile_sync_context(self):
        p = CodeProfiler()
        with p.profile_sync("test.block"):
            time.sleep(0.02)
        summary = p.summary()
        assert summary["spans"]["test.block"]["calls"] == 1
        assert summary["spans"]["test.block"]["total_ms"] >= 15

    @pytest.mark.asyncio
    async def test_profile_async_context(self):
        p = CodeProfiler()
        async with p.profile("test.async_block"):
            await asyncio.sleep(0.02)
        summary = p.summary()
        assert summary["spans"]["test.async_block"]["calls"] == 1
        assert summary["spans"]["test.async_block"]["total_ms"] >= 15

    def test_profile_fn_decorator(self):
        p = CodeProfiler()

        @p.profile_fn("test.func")
        def slow_func():
            time.sleep(0.02)
            return 42

        assert slow_func() == 42
        assert slow_func() == 42
        summary = p.summary()
        assert summary["spans"]["test.func"]["calls"] == 2
        assert summary["spans"]["test.func"]["min_ms"] >= 10
        assert summary["spans"]["test.func"]["max_ms"] >= summary["spans"]["test.func"]["min_ms"]

    @pytest.mark.asyncio
    async def test_profile_fn_async_decorator(self):
        p = CodeProfiler()

        @p.profile_fn("test.async_func")
        async def slow_async():
            await asyncio.sleep(0.02)
            return 42

        assert await slow_async() == 42
        summary = p.summary()
        assert summary["spans"]["test.async_func"]["calls"] == 1

    def test_summary_sorted_by_total(self):
        p = CodeProfiler()
        with p.profile_sync("slow"):
            time.sleep(0.03)
        with p.profile_sync("fast"):
            time.sleep(0.01)
        with p.profile_sync("fast"):
            time.sleep(0.01)
        spans = p.summary()["spans"]
        keys = list(spans.keys())
        assert keys[0] == "slow"  # highest total first

    def test_summary_empty(self):
        p = CodeProfiler()
        summary = p.summary()
        assert summary["spans"] == {}
        assert summary["total_ms"] == 0

    def test_avg_min_max(self):
        p = CodeProfiler()
        times = [50, 100, 200]
        for ms in times:
            p._add("test", ms)
        summary = p.summary()["spans"]["test"]
        assert summary["calls"] == 3
        assert summary["total_ms"] == 350
        assert summary["avg_ms"] == 116  # 350 // 3
        assert summary["min_ms"] == 50
        assert summary["max_ms"] == 200
