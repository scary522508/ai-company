from __future__ import annotations
import time
from typing import Any, TypedDict, Literal, TYPE_CHECKING
from datetime import datetime
from contextlib import asynccontextmanager

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class TimingTracker:
    """记录工作流各节点的执行耗时"""

    def __init__(self):
        self.entries: list[dict] = []

    def start_node(self, node: str, iteration: int, task_names: list[str] | None = None):
        self.entries.append({
            "node": node,
            "iteration": iteration,
            "start": time.monotonic(),
            "task_names": task_names or [],
        })

    def end_node(self, node: str, iteration: int) -> int | None:
        """结束计时，返回 duration_ms"""
        for entry in reversed(self.entries):
            if entry["node"] == node and entry.get("iteration") == iteration and "end" not in entry:
                entry["end"] = time.monotonic()
                entry["duration_ms"] = int((entry["end"] - entry["start"]) * 1000)
                return entry["duration_ms"]
        return None

    def summary(self) -> dict:
        """汇总：各节点总耗时、总耗时"""
        node_totals: dict[str, int] = {}
        for e in self.entries:
            if "duration_ms" in e:
                node_totals[e["node"]] = node_totals.get(e["node"], 0) + e["duration_ms"]
        return {
            "nodes": node_totals,
            "total_ms": sum(node_totals.values()),
        }


class TokenTracker:
    """记录工作流各节点的 Token 消耗"""

    def __init__(self):
        self.entries: list[dict] = []

    def add_usage(self, node: str, usage: dict):
        """记录一次 LLM 调用的 token 消耗"""
        self.entries.append({
            "node": node,
            "input_tokens": usage.get("input_tokens", 0) or 0,
            "output_tokens": usage.get("output_tokens", 0) or 0,
            "total_tokens": usage.get("total_tokens", 0) or 0,
        })

    def summary(self) -> dict:
        """汇总：每节点 totals + 总计 + llm_calls 计数"""
        node_totals: dict[str, dict] = {}
        for e in self.entries:
            n = e["node"]
            if n not in node_totals:
                node_totals[n] = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0, "llm_calls": 0}
            node_totals[n]["input_tokens"] += e["input_tokens"]
            node_totals[n]["output_tokens"] += e["output_tokens"]
            node_totals[n]["total_tokens"] += e["total_tokens"]
            node_totals[n]["llm_calls"] += 1

        return {
            "nodes": node_totals,
            "total_tokens": sum(v["total_tokens"] for v in node_totals.values()),
            "total_input_tokens": sum(v["input_tokens"] for v in node_totals.values()),
            "total_output_tokens": sum(v["output_tokens"] for v in node_totals.values()),
            "total_llm_calls": sum(v["llm_calls"] for v in node_totals.values()),
        }


class CodeProfiler:
    """代码级性能剖析器 — 追踪任意代码块的耗时和调用次数

    用法:
        profiler = CodeProfiler()

        # 方式1: 上下文管理器
        async with profiler.profile("db.query"):
            await db.execute(...)

        # 方式2: 装饰器
        @profiler.profile_fn("llm.invoke")
        async def my_func(): ...

        profiler.summary() → {
            "spans": {
                "db.query": {"total_ms": 1234, "calls": 5, "avg_ms": 246, "min_ms": 100, "max_ms": 800},
                ...
            },
            "total_ms": 5000,
        }
    """

    def __init__(self):
        self._records: dict[str, dict] = {}

    @asynccontextmanager
    async def profile(self, name: str):
        """异步上下文管理器，追踪代码块耗时"""
        start = time.monotonic()
        yield
        duration_ms = int((time.monotonic() - start) * 1000)
        self._add(name, duration_ms)

    def profile_sync(self, name: str):
        """同步上下文管理器，追踪同步代码块耗时"""
        class _Ctx:
            def __init__(self_):
                self_._start = time.monotonic()
            def __enter__(self_):
                return self_
            def __exit__(self_, *args):
                duration_ms = int((time.monotonic() - self_._start) * 1000)
                self._add(name, duration_ms)
        return _Ctx()

    def profile_fn(self, name: str):
        """装饰器，追踪函数耗时"""
        import asyncio
        import functools as _ftools
        def decorator(func):
            if asyncio.iscoroutinefunction(func):
                @_ftools.wraps(func)
                async def wrapper(*args, **kwargs):
                    start = time.monotonic()
                    try:
                        return await func(*args, **kwargs)
                    finally:
                        duration_ms = int((time.monotonic() - start) * 1000)
                        self._add(name, duration_ms)
                return wrapper
            else:
                @_ftools.wraps(func)
                def wrapper(*args, **kwargs):
                    start = time.monotonic()
                    try:
                        return func(*args, **kwargs)
                    finally:
                        duration_ms = int((time.monotonic() - start) * 1000)
                        self._add(name, duration_ms)
                return wrapper
        return decorator

    def _add(self, name: str, duration_ms: int):
        if name not in self._records:
            self._records[name] = {"total_ms": 0, "calls": 0, "min_ms": float("inf"), "max_ms": 0}
        r = self._records[name]
        r["total_ms"] += duration_ms
        r["calls"] += 1
        r["min_ms"] = min(r["min_ms"], duration_ms)
        r["max_ms"] = max(r["max_ms"], duration_ms)

    def summary(self) -> dict:
        spans = {}
        for name, r in self._records.items():
            spans[name] = {
                "total_ms": r["total_ms"],
                "calls": r["calls"],
                "avg_ms": r["total_ms"] // r["calls"] if r["calls"] else 0,
                "min_ms": r["min_ms"] if r["min_ms"] != float("inf") else 0,
                "max_ms": r["max_ms"],
            }
        # 按总耗时降序
        sorted_spans = dict(sorted(spans.items(), key=lambda x: x[1]["total_ms"], reverse=True))
        return {
            "spans": sorted_spans,
            "total_ms": sum(r["total_ms"] for r in self._records.values()),
        }

    def snapshot(self) -> dict:
        """返回当前所有 span 的深拷贝快照（用于节点级 diff）"""
        import copy
        return copy.deepcopy(self._records)


class CompanyState(TypedDict, total=False):
    """公司级别的共享状态 - 工作流图的核心状态"""
    company_id: str
    requirement: str

    # 工作流阶段
    stage: Literal[
        "idle",
        "analyzing",
        "awaiting_review",
        "approved",
        "decomposing",
        "contracting",
        "executing",
        "completed",
        "failed",
        "cancelled",
        "conflict_review",
    ]

    # 分析结果
    analysis_report: str
    product_doc: str

    # 任务列表 (序列化为 dicts)
    tasks: list[dict[str, Any]]
    dependency_graph: dict[str, list[str]]

    # Agent 分配 {task_name: agent_id}
    agent_assignments: dict[str, str]

    # 人工审核
    review_approved: bool
    review_comment: str

    # 执行结果
    results: dict[str, str]
    errors: dict[str, str]

    # 工作目录（沙箱根目录）
    workdir: str

    # 元数据
    created_at: str
    updated_at: str

    # 内部临时字段（引擎注入，不持久化）
    _db: AsyncSession
    _ready_tasks: list[dict[str, Any]]
    _timing: TimingTracker
    _token_tracker: TokenTracker
    _profiler: CodeProfiler
    role_requirements: list[dict[str, Any]]  # 架构师输出的角色需求清单
    _manifest: Any          # Manifest | None — 契约定义
    _contract_orchestrator: Any  # ContractOrchestrator | None — 并行协调器

    # 契约生成产物
    openapi_path: str       # openapi.yaml 文件路径
    test_plan_path: str     # test-plan.md 文件路径


def create_initial_state(
    company_id: str,
    requirement: str,
    workdir: str = "",
) -> CompanyState:
    return CompanyState(
        company_id=company_id,
        requirement=requirement,
        stage="idle",
        analysis_report="",
        product_doc="",
        tasks=[],
        dependency_graph={},
        agent_assignments={},
        review_approved=False,
        results={},
        errors={},
        workdir=workdir,
        created_at=datetime.now().isoformat(),
        updated_at=datetime.now().isoformat(),
        _timing=TimingTracker(),
        _token_tracker=TokenTracker(),
        _profiler=CodeProfiler(),
    )
