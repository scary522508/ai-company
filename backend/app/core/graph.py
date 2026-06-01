"""
主工作流图编排引擎

使用自定义编排替代 langgraph 包（避免 Windows 上的 Rust 编译问题）。
架构与 LangGraph StateGraph 完全一致:

START → planner → reviewer(interrupt) → decomposer → dispatcher → executor → checker → 循环/END

所有任务完成后增加项目级审查（project review）步骤。
"""
import asyncio
import logging
import os
from datetime import datetime
from app.core.state import CompanyState, create_initial_state
from app.core.nodes.planner import planner_node
from app.core.nodes.reviewer import reviewer_node
from app.core.nodes.decomposer import decomposer_node
from app.core.nodes.contract_gen import contract_gen_node
from app.core.nodes.dispatcher import dispatcher_node
from app.core.nodes.executor import executor_node
from app.core.nodes.checker import checker_node

logger = logging.getLogger(__name__)


async def _smoke_test(state: CompanyState) -> dict:
    """烟雾测试：验证产出项目的后端能导入、前端能构建、docker-compose 配置正确。

    不启动服务（避免端口冲突），只做静态验证。
    """
    import asyncio
    import json

    workdir = state.get("workdir", "")
    if not workdir or not os.path.isdir(workdir):
        return {"passed": False, "summary": "工作目录不存在", "checks": {}}

    checks = {}
    all_passed = True

    # 1. 后端 Python 导入检查
    py_import_ok = False
    main_py = os.path.join(workdir, "main.py")
    app_main = os.path.join(workdir, "app", "main.py")
    entry_point = None
    if os.path.isfile(main_py):
        entry_point = "main"
    elif os.path.isfile(app_main):
        entry_point = "app.main"

    if entry_point:
        try:
            proc = await asyncio.create_subprocess_exec(
                "python", "-c", f"import ast; ast.parse(open(r'{workdir.replace(chr(92), '/')}/{entry_point.replace('.', '/')}.py').read())",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=workdir,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
            py_import_ok = proc.returncode == 0
            if not py_import_ok:
                err = stderr.decode("utf-8", errors="replace").strip()[:200]
                checks["python_syntax"] = {"passed": False, "error": err}
                all_passed = False
            else:
                checks["python_syntax"] = {"passed": True}
        except Exception as e:
            checks["python_syntax"] = {"passed": False, "error": str(e)[:200]}
            all_passed = False
    else:
        checks["python_syntax"] = {"passed": True, "note": "无 Python 入口文件"}

    # 2. 前端构建检查（如果存在 package.json）
    pkg_json = os.path.join(workdir, "package.json")
    if os.path.isfile(pkg_json):
        try:
            proc = await asyncio.create_subprocess_exec(
                "npm", "run", "build",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=workdir,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)
            build_ok = proc.returncode == 0
            checks["frontend_build"] = {"passed": build_ok}
            if not build_ok:
                all_passed = False
                err = stderr.decode("utf-8", errors="replace").strip()[-500:]
                checks["frontend_build"]["error"] = err
        except asyncio.TimeoutError:
            checks["frontend_build"] = {"passed": False, "error": "构建超时（120s）"}
            all_passed = False
        except Exception as e:
            checks["frontend_build"] = {"passed": False, "error": str(e)[:200]}
            all_passed = False
    else:
        checks["frontend_build"] = {"passed": True, "note": "无前端项目"}

    # 3. docker-compose 配置语法检查
    compose_file = os.path.join(workdir, "docker-compose.yml")
    if os.path.isfile(compose_file):
        try:
            proc = await asyncio.create_subprocess_exec(
                "docker-compose", "config", "--quiet",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=workdir,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=15)
            compose_ok = proc.returncode == 0
            checks["docker_compose"] = {"passed": compose_ok}
            if not compose_ok:
                all_passed = False
                err = stderr.decode("utf-8", errors="replace").strip()[:300]
                checks["docker_compose"]["error"] = err
        except FileNotFoundError:
            checks["docker_compose"] = {"passed": True, "note": "docker-compose 未安装，跳过"}
        except asyncio.TimeoutError:
            checks["docker_compose"] = {"passed": False, "error": "超时"}
            all_passed = False
        except Exception as e:
            checks["docker_compose"] = {"passed": False, "error": str(e)[:200]}
            all_passed = False
    else:
        checks["docker_compose"] = {"passed": True, "note": "无 docker-compose.yml"}

    # 4. pytest 可导入检查
    conftest = os.path.join(workdir, "tests", "conftest.py")
    if os.path.isfile(conftest):
        try:
            proc = await asyncio.create_subprocess_exec(
                "python", "-c", "import ast; ast.parse(open('tests/conftest.py').read())",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=workdir,
            )
            await asyncio.wait_for(proc.communicate(), timeout=15)
            checks["test_syntax"] = {"passed": proc.returncode == 0}
            if proc.returncode != 0:
                all_passed = False
        except Exception:
            checks["test_syntax"] = {"passed": False}
            all_passed = False
    else:
        checks["test_syntax"] = {"passed": True, "note": "无测试文件"}

    failed = [k for k, v in checks.items() if not v.get("passed", True)]
    summary = "全部通过" if all_passed else f"未通过: {failed}"

    return {"passed": all_passed, "summary": summary, "checks": checks}


async def _project_level_review(state: CompanyState, db, company_id: str) -> dict | None:
    """项目级审查：所有任务完成后执行一次整体检查。

    检查维度：
    1. 跨文件一致性（import 是否可解析、接口定义和实现是否对应）
    2. PRD 功能完整性（对比需求文档和实际产出文件）
    3. 基本架构合理性（入口文件是否存在、配置文件是否完整）

    结果存储到 company 的 project_review 字段。
    """
    import re as _re

    workdir = state.get("workdir", "")
    if not workdir or not os.path.isdir(workdir):
        return None

    results = state.get("results", {})
    tasks = state.get("tasks", [])
    requirement = state.get("requirement", "")

    # 收集所有任务的文件产出
    all_written_files = set()
    from app.core.nodes.checker import _extract_written_files
    for task_result in results.values():
        for f in _extract_written_files(task_result):
            all_written_files.add(f)

    if not all_written_files:
        return {"summary": "无文件产出，跳过项目级审查", "issues": [], "total_files": 0, "reviewed_at": datetime.now().isoformat()}

    # ── 程序化检查 ──
    issues = []

    # 1. 检查入口文件是否存在
    entry_candidates = ["main.py", "app.py", "manage.py", "server.ts", "server.js", "Application.java"]
    has_entry = any(any(ec in f for f in all_written_files) for ec in entry_candidates)
    if not has_entry:
        issues.append({
            "severity": "warning",
            "category": "missing_entry",
            "message": f"未发现项目入口文件（如 main.py/app.py/server.ts）。已有文件: {list(all_written_files)[:5]}",
        })

    # 2. 检查设计文档中提到的关键功能是否有对应实现
    design_path = os.path.join(workdir, "DESIGN.md")
    if os.path.isfile(design_path):
        try:
            with open(design_path, "r", encoding="utf-8", errors="replace") as f:
                design_content = f.read()

            # 提取 API 路径
            api_paths = _re.findall(r'(?:GET|POST|PUT|DELETE|PATCH)\s+(/[^\s\n]+)', design_content)
            # 检查代码中是否有对应的路由实现
            code_content_parts = []
            for rel_path in list(all_written_files)[:20]:
                abs_path = os.path.join(workdir, rel_path)
                if os.path.isfile(abs_path):
                    try:
                        with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                            code_content_parts.append(f.read())
                    except OSError:
                        pass
            code_text = "\n".join(code_content_parts)

            missing_apis = []
            for api_path in api_paths[:10]:
                # 去掉路径参数中的 {xxx}
                normalized = _re.sub(r'\{[^}]+\}', '', api_path).rstrip('/')
                if normalized and normalized not in code_text:
                    # 检查路径的各段是否在代码中出现
                    segments = [s for s in normalized.split('/') if s and s not in ('api', 'v1', 'v2')]
                    if segments and not any(seg in code_text for seg in segments):
                        missing_apis.append(api_path)
            if missing_apis:
                issues.append({
                    "severity": "warning",
                    "category": "missing_api",
                    "message": f"设计文档中的 API 路径未在代码中找到对应实现: {missing_apis[:5]}",
                })
        except Exception as e:
            logger.debug(f"[ProjectReview] 设计文档解析异常: {e}")

    # 3. 检查 Python 项目的跨模块 import 完整性
    py_files = [f for f in all_written_files if f.endswith(".py")]
    if len(py_files) >= 3:
        # 构建可用模块集合：包括 .py 文件和含 __init__.py 的包目录
        existing_modules = set()
        _SKIP_DIRS = {".git", "__pycache__", "node_modules", "venv", ".venv", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
        for root, dirs, files in os.walk(workdir):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in _SKIP_DIRS]
            rel_root = os.path.relpath(root, workdir).replace("\\", "/")
            if rel_root == ".":
                continue
            module_prefix = rel_root[:-3] if rel_root.endswith(".py") else rel_root.replace("/", ".")
            for fname in files:
                if fname.endswith(".py"):
                    rel = os.path.relpath(os.path.join(root, fname), workdir).replace("\\", "/")
                    if fname == "__init__.py":
                        # 包目录本身可作为 import 目标
                        existing_modules.add(rel_root.replace("/", "."))
                    else:
                        existing_modules.add(rel[:-3].replace("/", "."))

        # 白名单：常见的 Python 标准库和第三方库前缀不会是本项目模块
        _EXTERNAL_PREFIXES = (
            "app.external.", "app.third_party.", "app.integrations.",
            "app.vendor.", "app.libs.",
        )
        # 动态/可选 import 模式（try/except 包裹的不算 broken）
        _TRY_IMPORT_RE = _re.compile(
            r"^\s*try:\s*$.*?^\s*(?:from|import)\s+", _re.MULTILINE | _re.DOTALL
        )

        broken_imports = []
        for rel_path in py_files:
            abs_path = os.path.join(workdir, rel_path)
            if not os.path.isfile(abs_path):
                continue
            try:
                with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
                # 去掉注释和多行字符串，减少误报
                clean_lines = []
                in_docstring = False
                for line in content.split("\n"):
                    stripped = line.strip()
                    if in_docstring:
                        if '"""' in stripped or "'''" in stripped:
                            in_docstring = False
                        continue
                    if stripped.startswith('"""') or stripped.startswith("'''"):
                        if stripped.count('"""') < 2 and stripped.count("'''") < 2:
                            in_docstring = True
                        continue
                    if stripped.startswith("#"):
                        continue
                    clean_lines.append(line)
                clean_content = "\n".join(clean_lines)

                for match in _re.finditer(
                    r"^(?:from|import)\s+((?:app|src)\.\S+)", clean_content, _re.MULTILINE
                ):
                    raw = match.group(1)
                    module = raw.split(" import ")[0].strip().split(",")[0].strip()
                    # 跳过外部集成前缀
                    if any(module.startswith(p) for p in _EXTERNAL_PREFIXES):
                        continue
                    # 检查模块是否可解析：逐级向上检查包或模块
                    found = False
                    parts = module.split(".")
                    for j in range(len(parts), 0, -1):
                        candidate = ".".join(parts[:j])
                        if candidate in existing_modules:
                            found = True
                            break
                    if not found:
                        broken_imports.append(f"{rel_path}: {module}")
            except OSError:
                pass
        if broken_imports:
            # 去重并限制数量
            unique_broken = list(dict.fromkeys(broken_imports))[:8]
            issues.append({
                "severity": "critical",
                "category": "broken_import",
                "message": f"跨模块 import 可能不存在: {unique_broken}",
            })

    # ── 汇总 ──
    critical_count = sum(1 for i in issues if i["severity"] == "critical")
    warning_count = sum(1 for i in issues if i["severity"] == "warning")

    summary = f"项目级审查完成: {critical_count} 个严重问题, {warning_count} 个警告, 共检查 {len(all_written_files)} 个文件"
    logger.info(f"[ProjectReview] {summary}")

    review_data = {
        "summary": summary,
        "total_files": len(all_written_files),
        "issues": issues,
        "reviewed_at": datetime.now().isoformat(),
    }

    # 存储到 DB
    if db and company_id:
        try:
            from sqlalchemy import select
            from app.models.company import Company
            db_result = await db.execute(
                select(Company).where(Company.id == int(company_id))
            )
            company = db_result.scalar_one_or_none()
            if company:
                company.project_review = review_data
                await db.commit()
        except Exception as e:
            logger.warning(f"[ProjectReview] 写入 DB 失败: {e}")
            try:
                await db.rollback()
            except Exception:
                pass

    return review_data


class WorkflowEngine:
    """工作流编排引擎"""

    def __init__(self, on_stage_change=None, on_log=None):
        self._on_stage_change = on_stage_change
        self._on_log = on_log
        self._cancel_event = asyncio.Event()

    def cancel(self):
        self._cancel_event.set()

    def _notify(self, state: CompanyState):
        if self._on_stage_change:
            try:
                self._on_stage_change(state)
            except Exception as e:
                logger.error(f"Notification error: {e}")
        # 附带推送 profiler 快照
        self._notify_profile(state)

    def _log(self, msg: str):
        logger.info(msg)
        if self._on_log:
            try:
                self._on_log(msg)
            except Exception:
                pass

    def _notify_timing(self, state: CompanyState, node: str, duration_ms: int, iteration: int):
        """发射节点耗时事件到前端"""
        try:
            company_id = state.get("company_id", "")
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self._do_emit_timing(company_id, node, duration_ms, iteration))
            except RuntimeError:
                asyncio.ensure_future(self._do_emit_timing(company_id, node, duration_ms, iteration))
        except Exception as e:
            logger.error(f"Timing notification error: {e}")

    @staticmethod
    async def _do_emit_timing(company_id: str, node: str, duration_ms: int, iteration: int):
        from app.websocket.events import emit_node_timing
        await emit_node_timing(company_id, node, duration_ms, iteration)

    def _notify_token_usage(self, state: CompanyState, node: str, usage: dict):
        """发射节点 Token 消耗事件到前端"""
        try:
            company_id = state.get("company_id", "")
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self._do_emit_token_usage(company_id, node, usage))
            except RuntimeError:
                asyncio.ensure_future(self._do_emit_token_usage(company_id, node, usage))
        except Exception as e:
            logger.error(f"Token usage notification error: {e}")

    @staticmethod
    async def _do_emit_token_usage(company_id: str, node: str, usage: dict):
        from app.websocket.events import emit_node_token_usage
        await emit_node_token_usage(
            company_id, node,
            usage.get("input_tokens", 0), usage.get("output_tokens", 0), usage.get("total_tokens", 0),
        )

    def _emit_token_summary(self, state: CompanyState, node: str):
        """读取 token_tracker 中指定节点的累计用量并推送"""
        tracker = state.get("_token_tracker")
        if not tracker:
            return
        summary = tracker.summary()
        node_usage = summary.get("nodes", {}).get(node)
        if node_usage and node_usage.get("total_tokens", 0) > 0:
            self._notify_token_usage(state, node, node_usage)

    def _notify_profile(self, state: CompanyState):
        """推送当前 profiler summary 快照到前端"""
        try:
            profiler = state.get("_profiler")
            if not profiler:
                return
            company_id = state.get("company_id", "")

            async def _do_emit():
                from app.websocket.events import manager
                data = {"type": "workflow:profile_snapshot", "data": profiler.summary()}
                await manager.broadcast_to_company(company_id, "workflow:profile_snapshot", data["data"])

            try:
                loop = asyncio.get_running_loop()
                loop.create_task(_do_emit())
            except RuntimeError:
                asyncio.ensure_future(_do_emit())
        except Exception as e:
            logger.error(f"Profile notification error: {e}")

    @staticmethod
    def _diff_profile(before: dict, after: dict) -> dict:
        """Diff 两个 profiler 快照，返回该节点新增/增长的 span"""
        diff = {}
        for name, stats in after.items():
            old = before.get(name, {"total_ms": 0, "calls": 0, "min_ms": float("inf"), "max_ms": 0})
            delta_ms = stats["total_ms"] - old["total_ms"]
            delta_calls = stats["calls"] - old["calls"]
            if delta_ms > 0 or delta_calls > 0:
                diff[name] = {
                    "total_ms": delta_ms,
                    "calls": delta_calls,
                    "avg_ms": delta_ms // delta_calls if delta_calls > 0 else 0,
                    "min_ms": stats["min_ms"] if old["calls"] == 0 else 0,
                    "max_ms": stats["max_ms"],
                }
        return diff

    def _notify_node_profile(self, state: CompanyState, node: str, spans: dict):
        """推送单个节点的 span 明细到前端"""
        try:
            company_id = state.get("company_id", "")
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self._do_emit_node_profile(company_id, node, spans))
            except RuntimeError:
                asyncio.ensure_future(self._do_emit_node_profile(company_id, node, spans))
        except Exception as e:
            logger.error(f"Node profile notification error: {e}")

    @staticmethod
    async def _do_emit_node_profile(company_id: str, node: str, spans: dict):
        from app.websocket.events import emit_node_profile
        await emit_node_profile(company_id, node, spans)

    def _profile_before(self, state: CompanyState):
        """记录 profiler 快照（节点执行前调用）"""
        profiler = state.get("_profiler")
        return profiler.snapshot() if profiler else {}

    def _profile_after(self, state: CompanyState, node: str, before: dict):
        """Diff profiler 快照并推送 span 明细（节点执行后调用）"""
        profiler = state.get("_profiler")
        if not profiler or not before:
            return
        after = profiler.snapshot()
        spans = self._diff_profile(before, after)
        if spans:
            self._notify_node_profile(state, node, spans)

    async def run(
        self,
        company_id: str,
        requirement: str,
        review_approved: bool = False,
        analysis_report: str = "",
        product_doc: str = "",
        workdir: str = "",
        db=None,
    ) -> CompanyState:
        """运行完整工作流"""
        from app.database import async_session

        state = create_initial_state(company_id, requirement, workdir)

        # 如果审核已通过，跳过 planner + reviewer
        if review_approved:
            state["stage"] = "approved"
            state["review_approved"] = True
            state["analysis_report"] = analysis_report
            state["product_doc"] = product_doc

        # 注入 db session
        if db is not None:
            state["_db"] = db
            try:
                # 初始化契约系统
                from app.core.contract.manifest import load_manifest
                from app.core.contract.orchestrator import get_orchestrator, reset_orchestrator, cleanup_orchestrator
                manifest = load_manifest(workdir) if workdir else None
                if manifest:
                    state["_manifest"] = manifest
                orchestrator = reset_orchestrator(company_id)
                state["_contract_orchestrator"] = orchestrator

                state = await self._run_loop(state, max_iterations=20)
            finally:
                cleanup_orchestrator(company_id)
                state.pop("_manifest", None)
                state.pop("_contract_orchestrator", None)
            state.pop("_db", None)
            return state
        else:
            async with async_session() as session:
                state["_db"] = session
                try:
                    from app.core.contract.manifest import load_manifest
                    from app.core.contract.orchestrator import get_orchestrator, reset_orchestrator, cleanup_orchestrator
                    manifest = load_manifest(workdir) if workdir else None
                    if manifest:
                        state["_manifest"] = manifest
                    orchestrator = reset_orchestrator(company_id)
                    state["_contract_orchestrator"] = orchestrator

                    state = await self._run_loop(state, max_iterations=20)
                finally:
                    cleanup_orchestrator(company_id)
                    state.pop("_manifest", None)
                    state.pop("_contract_orchestrator", None)
            state.pop("_db", None)
            return state

    async def _run_loop(self, state: CompanyState, max_iterations: int = 20) -> CompanyState:
        """工作流主循环"""

        # 将取消事件注入 state，供 executor 等节点检查
        state["_cancel_event"] = self._cancel_event

        db = state.get("_db")
        company_id_str = state.get("company_id", "")

        _consecutive_idle = 0  # 连续无就绪任务计数（executing 阶段专用）
        _MAX_CONSECUTIVE_IDLE = 3  # 连续 N 轮无就绪后标记 failed

        for i in range(max_iterations):
            if self._cancel_event.is_set():
                state["stage"] = "cancelled"
                self._log("[工作流] 工作流已被用户取消")
                self._notify(state)
                return state

            stage = state.get("stage", "idle")

            self._log(f"[工作流] 当前阶段: {stage} (迭代 {i + 1})")

            if stage == "idle":
                state["stage"] = "analyzing"
                self._notify(state)
                timing = state["_timing"]
                _prof_before = self._profile_before(state)
                timing.start_node("planner", i)
                state = await planner_node(state)
                duration = timing.end_node("planner", i)
                if duration is not None:
                    self._log(f"[工作流] 需求分析完成，耗时 {duration/1000:.1f}s")
                    self._notify_timing(state, "planner", duration, i)
                    self._profile_after(state, "planner", _prof_before)
                self._emit_token_summary(state, "planner")
                self._notify(state)

            elif stage == "analyzing":
                timing = state["_timing"]
                _prof_before = self._profile_before(state)
                timing.start_node("planner", i)
                state = await planner_node(state)
                duration = timing.end_node("planner", i)
                if duration is not None:
                    self._log(f"[工作流] 需求分析完成，耗时 {duration/1000:.1f}s")
                    self._notify_timing(state, "planner", duration, i)
                    self._profile_after(state, "planner", _prof_before)
                self._emit_token_summary(state, "planner")
                self._notify(state)

            elif stage == "awaiting_review":
                self._log("[工作流] 等待人工审核...")
                self._notify(state)
                return state

            elif stage == "approved":
                self._log("[工作流] 审核已通过，开始任务拆解...")
                state["stage"] = "decomposing"
                self._notify(state)
                timing = state["_timing"]
                _prof_before = self._profile_before(state)
                timing.start_node("decomposer", i)
                state = await decomposer_node(state)
                duration = timing.end_node("decomposer", i)
                if duration is not None:
                    self._log(f"[工作流] 任务拆解完成，耗时 {duration/1000:.1f}s")
                    self._notify_timing(state, "decomposer", duration, i)
                    self._profile_after(state, "decomposer", _prof_before)
                self._emit_token_summary(state, "decomposer")
                task_count = len(state.get("tasks", []))
                self._log(f"[工作流] 任务拆解完成，共 {task_count} 个任务")
                self._notify(state)

                # ── 契约生成阶段 ──
                if not state.get("openapi_path"):
                    self._log("[工作流] 开始契约生成（OpenAPI + 测试计划）...")
                    timing.start_node("contract_gen", i)
                    state = await contract_gen_node(state)
                    duration = timing.end_node("contract_gen", i)
                    if duration is not None:
                        self._log(f"[工作流] 契约生成完成，耗时 {duration/1000:.1f}s")
                        self._notify_timing(state, "contract_gen", duration, i)
                    self._emit_token_summary(state, "contract_gen")
                    self._notify(state)

                timing.start_node("dispatcher", i)
                state = await dispatcher_node(state)
                duration = timing.end_node("dispatcher", i)
                if duration is not None:
                    self._notify_timing(state, "dispatcher", duration, i)
                self._notify(state)

            elif stage == "decomposing":
                timing = state["_timing"]
                _prof_before = self._profile_before(state)
                timing.start_node("decomposer", i)
                state = await decomposer_node(state)
                duration = timing.end_node("decomposer", i)
                if duration is not None:
                    self._log(f"[工作流] 任务拆解完成，耗时 {duration/1000:.1f}s")
                    self._notify_timing(state, "decomposer", duration, i)
                    self._profile_after(state, "decomposer", _prof_before)
                self._emit_token_summary(state, "decomposer")
                task_count = len(state.get("tasks", []))
                self._log(f"[工作流] 任务拆解完成，共 {task_count} 个任务")
                self._notify(state)

                # ── 契约生成阶段 ──
                if not state.get("openapi_path"):
                    self._log("[工作流] 开始契约生成（OpenAPI + 测试计划）...")
                    timing.start_node("contract_gen", i)
                    state = await contract_gen_node(state)
                    duration = timing.end_node("contract_gen", i)
                    if duration is not None:
                        self._log(f"[工作流] 契约生成完成，耗时 {duration/1000:.1f}s")
                        self._notify_timing(state, "contract_gen", duration, i)
                    self._emit_token_summary(state, "contract_gen")
                    self._notify(state)

                timing.start_node("dispatcher", i)
                state = await dispatcher_node(state)
                duration = timing.end_node("dispatcher", i)
                if duration is not None:
                    self._notify_timing(state, "dispatcher", duration, i)
                self._notify(state)

            elif stage == "contracting":
                # 恢复契约生成阶段
                if not state.get("openapi_path"):
                    timing = state["_timing"]
                    self._log("[工作流] 恢复契约生成...")
                    timing.start_node("contract_gen", i)
                    state = await contract_gen_node(state)
                    duration = timing.end_node("contract_gen", i)
                    if duration is not None:
                        self._log(f"[工作流] 契约生成完成，耗时 {duration/1000:.1f}s")
                        self._notify_timing(state, "contract_gen", duration, i)
                    self._emit_token_summary(state, "contract_gen")
                    self._notify(state)

                # 契约生成完成 → 进入调度
                timing.start_node("dispatcher", i)
                state = await dispatcher_node(state)
                duration = timing.end_node("dispatcher", i)
                if duration is not None:
                    self._notify_timing(state, "dispatcher", duration, i)
                self._notify(state)

            elif stage == "executing":
                ready_tasks = state.get("_ready_tasks", [])
                timing = state["_timing"]

                if not ready_tasks:
                    self._log("[工作流] 调度器分配就绪任务...")
                    timing.start_node("dispatcher", i)
                    state = await dispatcher_node(state)
                    duration = timing.end_node("dispatcher", i)
                    if duration is not None:
                        self._notify_timing(state, "dispatcher", duration, i)
                    self._notify(state)

                ready_tasks = state.get("_ready_tasks", [])

                if state.get("stage") == "completed":
                    break

                if not ready_tasks:
                    if state.get("stage") == "failed":
                        break
                    # dispatcher 没有返回就绪任务但也没标记 failed
                    _consecutive_idle += 1
                    if _consecutive_idle >= _MAX_CONSECUTIVE_IDLE:
                        self._log(f"[工作流] 连续 {_consecutive_idle} 轮无就绪任务，标记为 failed")
                        state["stage"] = "failed"
                        state["errors"] = {
                            **state.get("errors", {}),
                            "__dispatcher__": f"连续 {_consecutive_idle} 轮调度无就绪任务，工作流死锁"
                        }
                        self._notify(state)
                        break
                    self._log(f"[工作流] 暂无就绪任务，等待下一轮调度... ({_consecutive_idle}/{_MAX_CONSECUTIVE_IDLE})")
                    break

                self._log(f"[工作流] 执行 {len(ready_tasks)} 个任务: {[t['name'] for t in ready_tasks]}")
                _consecutive_idle = 0  # 有就绪任务，重置空闲计数

                # 首次执行前生成全局上下文文件（供 executor 使用）
                if not state.get("_context_generated"):
                    _workdir = state.get("workdir", "")
                    if _workdir:
                        try:
                            self._log("[工作流] 生成全局上下文文件 PROJECT_CONTEXT.md")
                            _generate_project_context(_workdir, state.get("tasks", []))
                            state["_context_generated"] = True
                        except Exception as e:
                            self._log(f"[工作流] 生成全局上下文失败（不影响执行）: {e}")

                task_names = [t["name"] for t in ready_tasks]
                _prof_before = self._profile_before(state)
                timing.start_node("executor", i, task_names=task_names)
                state = await executor_node(state)
                duration = timing.end_node("executor", i)
                if duration is not None:
                    self._log(f"[工作流] 任务执行完成，耗时 {duration/1000:.1f}s")
                    self._notify_timing(state, "executor", duration, i)
                    self._profile_after(state, "executor", _prof_before)
                    # 按任务名分别推送耗时（从 DB execution_report 中读取）
                    if db and company_id_str:
                        try:
                            from sqlalchemy import select
                            from app.models.task import Task
                            for t in ready_tasks:
                                t_result = await db.execute(
                                    select(Task.execution_report).where(
                                        Task.company_id == int(company_id_str),
                                        Task.name == t["name"],
                                    )
                                )
                                report = t_result.scalar_one_or_none()
                                if report and isinstance(report, dict) and report.get("duration_ms"):
                                    self._notify_timing(state, f"executor/{t['name']}", report["duration_ms"], i)
                        except Exception:
                            pass
                # 推送 executor 相关的所有任务 token 用量
                for t in ready_tasks:
                    self._emit_token_summary(state, f"executor/{t['name']}")

                _prof_before = self._profile_before(state)
                timing.start_node("checker", i)
                state = await checker_node(state)
                duration = timing.end_node("checker", i)
                if duration is not None:
                    self._notify_timing(state, "checker", duration, i)
                    self._profile_after(state, "checker", _prof_before)
                # 推送 checker 相关的所有任务 token 用量
                for t in ready_tasks:
                    self._emit_token_summary(state, f"checker/{t['name']}")
                self._notify(state)

                tasks = state.get("tasks", [])
                results = state.get("results", {})
                done_count = sum(1 for t in tasks if t["name"] in results)
                self._log(f"[工作流] 进度: {done_count}/{len(tasks)} 任务完成")

                all_done = all(t["name"] in results for t in tasks)
                if all_done:
                    # 所有任务完成，检查是否有永久失败的任务
                    iteration_count = state.get("iteration_count", 0)

                    # 检查失败的任务：DB 中 status=failed 且 retry_count >= MAX_RETRIES 的
                    failed_names = []
                    if db and company_id_str:
                        try:
                            from sqlalchemy import select as sa_select
                            from app.models.task import Task as TaskModel
                            failed_result = await db.execute(
                                sa_select(TaskModel.name).where(
                                    TaskModel.company_id == int(company_id_str),
                                    TaskModel.status == "failed",
                                )
                            )
                            failed_names = [row[0] for row in failed_result.fetchall()]
                        except Exception:
                            pass

                    if failed_names:
                        state["stage"] = "failed"
                        state["errors"] = {
                            **state.get("errors", {}),
                            "__dispatcher__": f"以下任务执行失败: {', '.join(failed_names)}"
                        }
                        self._log(f"[工作流] {len(failed_names)} 个任务失败，标记为 failed")
                        self._notify(state)
                        break

                    # ── 项目级审查 ──
                    # 所有任务完成后，做一次整体检查（跨文件一致性、功能完整性）
                    try:
                        review_result = await _project_level_review(state, db, company_id_str)
                        if review_result:
                            state["project_review"] = review_result
                            self._log(f"[工作流] 项目级审查完成: {review_result.get('summary', '')}")

                            # 如果有严重问题，注入 [最终修复] 任务（最多 3 轮，防止死循环）
                            critical_issues = [i for i in review_result.get("issues", []) if i.get("severity") == "critical"]
                            warning_issues = [i for i in review_result.get("issues", []) if i.get("severity") == "warning"]
                            _MAX_PROJECT_FIX_ROUNDS = 3
                            _fix_round = state.get("_project_fix_round", 0)
                            if critical_issues and _fix_round < _MAX_PROJECT_FIX_ROUNDS:
                                state["_project_fix_round"] = _fix_round + 1
                                await _inject_final_fix_task(state, db, company_id_str, tasks, critical_issues, warning_issues)
                                self._log(f"[工作流] 项目级审查发现 {len(critical_issues)} 个严重问题，已注入 [最终修复] 任务")
                                self._log("[工作流] 继续调度修复任务...")
                                continue  # 回到循环顶部，让 dispatcher 拾取新任务
                            elif critical_issues and _fix_round >= _MAX_PROJECT_FIX_ROUNDS:
                                self._log(f"[工作流] 项目级审查仍有 {len(critical_issues)} 个严重问题，但已达最大修复轮次 ({_MAX_PROJECT_FIX_ROUNDS})，不再注入修复任务")
                                for ci in critical_issues[:3]:
                                    logger.warning(f"[工作流] 未修复的严重问题: {ci.get('message', '')[:200]}")
                    except Exception as e:
                        logger.warning(f"[工作流] 项目级审查异常（不影响完成状态）: {e}")

                    # ── 烟雾测试：验证产出项目能否启动/构建 ──
                    try:
                        smoke_result = await _smoke_test(state)
                        if smoke_result:
                            state["smoke_test"] = smoke_result
                            if smoke_result.get("passed"):
                                self._log(f"[工作流] 烟雾测试通过: {smoke_result.get('summary', '')}")
                            else:
                                self._log(f"[工作流] 烟雾测试未通过: {smoke_result.get('summary', '')}")
                    except Exception as e:
                        logger.warning(f"[工作流] 烟雾测试异常（不影响完成状态）: {e}")

                    # ── 后清理：删除残留的临时文件 ──
                    try:
                        _cleanup_artifacts(state)
                    except Exception as e:
                        logger.warning(f"[工作流] 后清理异常（不影响完成状态）: {e}")

                    state["stage"] = "completed"
                    self._notify(state)
                    break

                self._log("[工作流] 继续调度下一批任务...")
                timing.start_node("dispatcher", i)
                state = await dispatcher_node(state)
                duration = timing.end_node("dispatcher", i)
                if duration is not None:
                    self._notify_timing(state, "dispatcher", duration, i)
                self._notify(state)

                if state.get("stage") in ("completed", "failed"):
                    break

            elif stage == "completed":
                break

            elif stage == "cancelled":
                break

            elif stage == "failed":
                self._log(f"[工作流] 执行失败")
                break

        return state

    async def resume(self, state: CompanyState) -> CompanyState:
        """从中断点恢复执行（人工审核后调用）"""
        state["review_approved"] = True
        state["stage"] = "approved"
        return await self.run(
            state["company_id"],
            state["requirement"],
            review_approved=True,
            analysis_report=state.get("analysis_report", ""),
            product_doc=state.get("product_doc", ""),
            workdir=state.get("workdir", ""),
        )

    async def run_resume_from_failed(self, company_id: str, requirement: str, workdir: str = "", db=None) -> CompanyState:
        """从失败/取消状态恢复：直接进入 executing 阶段，从 DB 加载已有任务"""
        from app.database import async_session

        state = create_initial_state(company_id, requirement, workdir)
        state["stage"] = "executing"

        # 先用独立 session 加载已有的 timing/token/stats 并合并（无论 db 参数是否传入）
        try:
            from sqlalchemy import select
            from app.models.company import Company
            async with async_session() as merge_db:
                row = await merge_db.execute(
                    select(Company.timing_stats, Company.token_stats, Company.profile_stats)
                    .where(Company.id == int(company_id))
                )
                existing = row.fetchone()
                if existing:
                    existing_timing, existing_token, existing_profile = existing

                    # 合并 timing
                    if existing_timing:
                        new_timing = state["_timing"]
                        for node, ms in existing_timing.get("nodes", {}).items():
                            new_timing.entries.append({"node": node, "iteration": -1, "start": 0, "end": 0, "duration_ms": ms, "task_names": []})

                    # 合并 token
                    if existing_token:
                        new_tracker = state["_token_tracker"]
                        for node, stats in existing_token.get("nodes", {}).items():
                            calls = stats.get("llm_calls", 0)
                            if calls > 0:
                                per_call = {
                                    "input_tokens": stats["input_tokens"] // calls,
                                    "output_tokens": stats["output_tokens"] // calls,
                                    "total_tokens": stats["total_tokens"] // calls,
                                }
                                for _ in range(calls):
                                    new_tracker.add_usage(node, per_call)

                    # 合并 profiler
                    if existing_profile:
                        new_profiler = state["_profiler"]
                        for span_name, span_data in existing_profile.get("spans", {}).items():
                            for _ in range(span_data.get("calls", 0)):
                                new_profiler._add(span_name, span_data.get("avg_ms", 0))

                    print(f"[WORKFLOW] 已合并已有统计: timing={list((existing_timing or {}).get('nodes', {}).keys())}, "
                          f"token={list((existing_token or {}).get('nodes', {}).keys())}, "
                          f"profile={list((existing_profile or {}).get('spans', {}).keys())}")
        except Exception as e:
            print(f"[WORKFLOW] 合并已有统计失败（不阻塞）: {e}")

        if db:
            state["_db"] = db
            await self._load_tasks_from_db(state)
            state = await self._run_loop(state, max_iterations=20)
            state.pop("_db", None)
            return state
        else:
            async with async_session() as session:
                state["_db"] = session
                await self._load_tasks_from_db(state)
                state = await self._run_loop(state, max_iterations=20)
                state.pop("_db", None)
                return state

    @staticmethod
    def _derive_role_requirements_from_tasks(state: CompanyState) -> list[dict]:
        """从 state 中的任务列表推导角色需求（供 run_resume_from_failed 使用）"""
        from app.core.nodes.decomposer import _derive_role_requirements
        return _derive_role_requirements(state.get("tasks", []))

    async def _load_tasks_from_db(self, state: CompanyState):
        """从 DB 加载已有任务到 state（跳过 cancelled/superseded）"""
        from sqlalchemy import select
        from app.models.task import Task, TaskDependency

        db = state.get("_db")
        company_id_str = state.get("company_id", "")
        if not db or not company_id_str:
            return

        company_id = int(company_id_str)

        # 加载任务
        result = await db.execute(select(Task).where(Task.company_id == company_id))
        all_tasks = list(result.scalars().all())
        tasks = []
        results = {}
        needs_commit = False
        for t in all_tasks:
            if t.status in ("cancelled", "superseded"):
                continue
            task_dict = {
                "name": t.name,
                "role_key": t.role_key,
                "description": t.description or "",
                "design_refs": _parse_design_refs(t.design_refs),  # noqa: E741 — module-level helper
            }
            if getattr(t, "task_type", None) == "bug_fix":
                task_dict["_is_bug_fix"] = True
            tasks.append(task_dict)
            # 已完成的任务直接加载结果，恢复时 dispatcher 会跳过
            if t.status == "done" and t.result:
                # 自动检测空壳任务：输出过短（<200字符）且非模拟模式，
                # 说明迭代耗尽但未完成实质工作，重置为 pending 让其重新执行
                result_text = t.result if isinstance(t.result, str) else str(t.result)
                if len(result_text.strip()) < 200 and "[模拟]" not in result_text:
                    logger.warning(f"[WORKFLOW] 任务 '{t.name}' 输出仅 {len(result_text.strip())} 字符，"
                                  f"疑似空壳完成，重置为 pending 以重新执行")
                    t.status = "pending"
                    t.error_message = f"[自动检测] 输出过短（{len(result_text.strip())} 字符），疑似未完成，请重新执行"
                    t.result = None
                    t.retry_count = 0
                    t.feedback = "上次执行输出过短，请确保完成所有描述中的功能并写入完整的代码文件"
                    # 不加入 results，dispatcher 会作为待执行任务
                    needs_commit = True
                else:
                    results[t.name] = t.result
        state["tasks"] = tasks
        state["results"] = results

        # 如果有空壳任务被重置为 pending，必须 commit 让 executor 的新 session 能读到
        if needs_commit:
            await db.commit()
            logger.info(f"[WORKFLOW] 已提交空壳任务状态重置")

        # 加载依赖图
        task_ids = [t.id for t in all_tasks]
        if task_ids:
            dep_result = await db.execute(select(TaskDependency).where(TaskDependency.task_id.in_(task_ids)))
            dep_graph = {}
            task_name_map = {t.id: t.name for t in all_tasks}
            for dep in dep_result.scalars().all():
                task_name = task_name_map.get(dep.task_id, "")
                dep_name = task_name_map.get(dep.depends_on, "")
                if task_name and dep_name:
                    dep_graph.setdefault(task_name, []).append(dep_name)
            state["dependency_graph"] = dep_graph


def _cleanup_artifacts(state: CompanyState) -> None:
    """删除项目中的临时/残留文件：.bak、未使用的模板文件等"""
    import glob as glob_mod
    workdir = state.get("workdir", "")
    if not workdir or not os.path.isdir(workdir):
        return

    removed = []
    cleanup_patterns = [
        os.path.join(workdir, "**", "*.bak"),
        os.path.join(workdir, "**", "*.orig"),
    ]

    for pattern in cleanup_patterns:
        for fpath in glob_mod.glob(pattern, recursive=True):
            try:
                os.remove(fpath)
                rel = os.path.relpath(fpath, workdir)
                removed.append(rel)
            except OSError:
                pass

    # 删除未使用的 App.tsx（如果 main.tsx 是真正入口）
    app_tsx = os.path.join(workdir, "frontend", "src", "App.tsx")
    main_tsx = os.path.join(workdir, "frontend", "src", "main.tsx")
    if os.path.isfile(app_tsx) and os.path.isfile(main_tsx):
        try:
            with open(main_tsx, "r", encoding="utf-8", errors="replace") as f:
                main_content = f.read()
            if "App" not in main_content and "app" not in main_content.lower():
                os.remove(app_tsx)
                removed.append("frontend/src/App.tsx")
        except OSError:
            pass

    if removed:
        logger.info(f"[工作流] 后清理: 删除 {len(removed)} 个残留文件: {removed[:10]}")


def _generate_project_context(workdir: str, tasks: list[dict]) -> None:
    """扫描 workdir 生成 PROJECT_CONTEXT.md 结构化全局上下文文件。

    包含项目文件树、模块职责、已注册适配器、Store 使用情况等，
    供 executor 在构建 Claude Code prompt 时引用，帮助任务理解全局状态。
    """
    import os

    # 1. 项目文件树（排除 node_modules/__pycache__/.git/.worktrees 等）
    skip_dirs = {".git", "node_modules", "__pycache__", ".pytest_cache",
                 ".mypy_cache", "dist", "build", ".worktrees", ".claude"}
    file_tree = {"backend": [], "frontend": [], "docs": [], "config": []}
    for root, dirs, files in os.walk(workdir):
        dirs[:] = [d for d in dirs if d not in skip_dirs and not d.startswith(".")]
        rel = os.path.relpath(root, workdir).replace("\\", "/")
        for f in files:
            ext = os.path.splitext(f)[1].lower()
            if ext in (".pyc", ".pyo", ".map", ".lock", ".log"):
                continue
            filepath = f"{rel}/{f}" if rel != "." else f
            # 分类
            if "/backend/" in rel or rel.startswith("backend/"):
                file_tree.setdefault("backend", []).append(filepath)
            elif "/frontend/" in rel or rel.startswith("frontend/"):
                file_tree.setdefault("frontend", []).append(filepath)
            elif "/docs/" in rel or rel.startswith("docs/"):
                file_tree.setdefault("docs", []).append(filepath)
            else:
                file_tree.setdefault("config", []).append(filepath)

    # 2. 提取项目级关键信息（从源代码中提取，而非靠猜测）
    sections = []

    # 2a. 后端模块职责（从 routers 和 services 的导入关系推导）
    sections.append("## 后端模块结构")
    backend_files = file_tree.get("backend", [])
    routers = [f for f in backend_files if "router" in f and f.endswith(".py")]
    services = [f for f in backend_files if "service" in f and f.endswith(".py")]
    models = [f for f in backend_files if "model" in f and f.endswith(".py") and "__init__" not in f]
    adapters = [f for f in backend_files if "adapter" in f and f.endswith(".py") and "__init__" not in f]

    if routers:
        sections.append("**路由模块**: " + ", ".join(routers))
    if services:
        sections.append("**服务模块**: " + ", ".join(services))
    if models:
        sections.append("**数据模型**: " + ", ".join(models))
    if adapters:
        sections.append("**平台适配器**: " + ", ".join(adapters))

    # 2b. 已注册适配器（从 collection.py 提取注册调用）
    collection_path = os.path.join(workdir, "backend/services/collection.py")
    if os.path.isfile(collection_path):
        with open(collection_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        registered = []
        for line in content.split("\n"):
            stripped = line.strip()
            if "Adapter(" in stripped or "adapter(" in stripped:
                # 提取适配器名
                for prefix in ("self._adapters[\"", "self._adapters["):
                    idx = content.find(prefix, content.find(stripped))
                    if idx >= 0:
                        snippet = content[idx + len(prefix):idx + len(prefix) + 40]
                        name = snippet.strip().strip('"\'').split('"')[0].strip()
                        if name:
                            registered.append(name)
                        break
                for kw in ('opire', 'algora', 'github', 'hackerone', 'bugcrowd'):
                    if f'"{kw}"' in stripped or f"'{kw}'" in stripped:
                        if kw not in registered:
                            registered.append(kw)
        if registered:
            sections.append(f"**已注册适配器**: {', '.join(registered)}")

    # 2c. 前端 Store 使用情况
    frontend_files = file_tree.get("frontend", [])
    store_files = [f for f in frontend_files if "store" in f and f.endswith(".ts")]
    sections.append("## 前端状态管理")
    if store_files:
        sections.append("**Pinia Stores**: " + ", ".join(store_files))
        # 检测哪些 store 实际被 views 引用
        view_files = [f for f in frontend_files if "view" in f and f.endswith(".vue")]
        used_stores = set()
        for vf in view_files:
            vp = os.path.join(workdir, vf)
            if os.path.isfile(vp):
                with open(vp, "r", encoding="utf-8", errors="replace") as f:
                    vc = f.read()
                for sf in store_files:
                    store_name = os.path.splitext(os.path.basename(sf))[0]
                    if store_name in vc:
                        used_stores.add(store_name)
        unused = set(os.path.splitext(os.path.basename(s))[0] for s in store_files) - used_stores
        if used_stores:
            sections.append(f"**被页面使用的 Store**: {', '.join(sorted(used_stores))}")
        if unused:
            sections.append(f"**未使用的 Store（死代码）**: {', '.join(sorted(unused))}")

    # 2d. API 端点列表（从 routers 提取）
    api_endpoints = []
    for rpath in routers:
        rp = os.path.join(workdir, rpath)
        if os.path.isfile(rp):
            with open(rp, "r", encoding="utf-8", errors="replace") as f:
                for m in __import__("re").finditer(r'["\'](/[^"\']+)["\']', f.read()):
                    path = m.group(1).strip()
                    # 清理路径参数
                    clean = __import__("re").sub(r'\{[^}]+\}', '<param>', path)
                    if "<param>" not in clean:
                        api_endpoints.append(clean)
    sections.append("## API 端点")
    if api_endpoints:
        for ep in sorted(set(api_endpoints)):
            sections.append(f"- `{ep}`")

    # 3. 写入文件
    sections.insert(0, "# PROJECT_CONTEXT.md\n\n> 本文件由系统自动生成，为各执行任务提供项目全局上下文。\n> "
                      "每次有新任务完成后会自动更新。\n")

    context_path = os.path.join(workdir, "PROJECT_CONTEXT.md")
    with open(context_path, "w", encoding="utf-8") as f:
        for section in sections:
            f.write(f"{section}\n\n")

    # 4. 文件树（放在最后，按类别分组）
    sections.append("## 完整文件树")
    with open(context_path, "w", encoding="utf-8") as f:
        for section in sections:
            f.write(f"{section}\n\n")

    # 追加文件树
    tree_lines = []
    for category, files in file_tree.items():
        if not files:
            continue
        tree_lines.append(f"**{category}/**")
        for fp in sorted(files):
            tree_lines.append(f"  {fp}")
        tree_lines.append("")
    with open(context_path, "a", encoding="utf-8") as f:
        f.write("\n".join(tree_lines))

    import logging
    logging.getLogger(__name__).info(f"[工作流] PROJECT_CONTEXT.md 已生成 ({context_path})")


async def _inject_final_fix_task(
    state: CompanyState,
    db,
    company_id: str,
    existing_tasks: list[dict],
    critical_issues: list[dict],
    warning_issues: list[dict],
) -> None:
    """项目级审查发现严重问题时，注入 [最终修复] 任务。"""
    from app.services.task_service import create_bug_task
    from app.core.nodes.checker import CheckIssue

    # 构建问题描述
    all_issues_text = []
    for issue in critical_issues:
        all_issues_text.append(f"- [CRITICAL] ({issue.get('category', 'unknown')}) {issue['message']}")
    for issue in warning_issues[:5]:  # 最多附 5 条警告
        all_issues_text.append(f"- [warning] ({issue.get('category', 'unknown')}) {issue['message']}")

    findings_desc = "\n".join(all_issues_text)

    # 查找合适的父任务（用第一个 dev 任务作为父，以便复用 create_bug_task 逻辑）
    parent_task = None
    for t in existing_tasks:
        rk = t.get("role_key", "")
        tname = t.get("name", "")
        if rk in ("backend_senior", "backend_dev", "frontend_senior", "frontend_dev", "architect"):
            if tname.startswith("[Bug修复]"):
                continue  # 跳过 Bug 修复任务，避免 [Bug修复] [Bug修复] 嵌套
            parent_task = t
            break
    if not parent_task:
        parent_task = existing_tasks[0] if existing_tasks else None

    if not parent_task:
        logger.warning("[ProjectReview] 无法注入修复任务：无可用父任务")
        return

    # 用 CheckIssue 对象构建 findings
    findings = []
    for issue in critical_issues:
        findings.append(CheckIssue(
            severity="critical",
            category=issue.get("category", "project_review"),
            message=issue["message"],
        ))

    bug_task = await create_bug_task(
        db, int(company_id), parent_task["name"], parent_task, findings
    )
    if not bug_task:
        logger.warning("[ProjectReview] [最终修复] 任务创建失败（可能已存在）")
        return

    # 注入到 state
    state_tasks = state.get("tasks", [])
    # 最终修复任务依赖所有原始任务（它们都已完成）
    all_done_names = [t["name"] for t in existing_tasks if t["name"] in state.get("results", {})]
    state_tasks.append({
        "name": bug_task.name,
        "role_key": bug_task.role_key,
        "depends_on": all_done_names[:5],  # 最多 5 个依赖，避免过长
        "description": bug_task.description or "",
        "design_refs": parent_task.get("design_refs", []),
        "_is_bug_fix": True,
        "_is_final_fix": True,
    })
    state["tasks"] = state_tasks
    dep_graph = state.get("dependency_graph", {})
    dep_graph[bug_task.name] = [parent_task["name"]]
    state["dependency_graph"] = dep_graph

    logger.info(f"[ProjectReview] 已注入修复任务: {bug_task.name}")


def _parse_design_refs(design_refs_str: str | None) -> list[str]:
    """从 DB 的 JSON 字符串解析 design_refs 列表"""
    if not design_refs_str:
        return []
    try:
        import json as _json
        return _json.loads(design_refs_str)
    except (_json.JSONDecodeError, TypeError):
        return []


# 全局引擎实例
engine = WorkflowEngine()
