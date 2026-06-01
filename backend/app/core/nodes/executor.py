"""Executor 节点 - 通过 Claude Code 子进程执行任务（支持并行）"""
import asyncio
import logging
import os
import re
import time
from datetime import datetime, timezone

from sqlalchemy import select

from app.websocket.events import emit_task_updated
from app.core.state import CompanyState
from app.core.claude_runner import run_claude_task_with_worktree

logger = logging.getLogger(__name__)


def _extract_task_summary(task_name: str, response_text: str) -> str:
    """从任务响应中提取摘要，供下游任务了解上游做了什么。"""
    created_files = re.findall(r'<<<FILE:(.+?)>>>', response_text)
    edited_files = re.findall(r'<<<EDIT:(.+?)>>>', response_text)
    all_files = list(dict.fromkeys(created_files + edited_files))

    # 截取响应前 500 字符作为核心说明
    core = response_text[:500] if len(response_text) > 500 else response_text
    # 去掉文件标记
    core = re.sub(r'<<<(?:FILE|EDIT):.+?>>>', '', core).strip()

    parts = []
    if all_files:
        parts.append(f"产出文件: {', '.join(all_files)}")
    parts.append(f"摘要: {core}")
    return "\n".join(parts)


def _build_dependency_context(task_name: str, task_depends_on: list[str], all_task_summaries: dict[str, str]) -> str:
    """构建上游依赖任务的完成摘要"""
    parts = []
    for dep_name in task_depends_on:
        summary = all_task_summaries.get(dep_name, "")
        if summary:
            parts.append(f"### 上游任务「{dep_name}」的完成摘要\n{summary}")
    if not parts:
        return ""
    return "【上游依赖任务的完成成果 — 请在此基础上继续开发，不要重复已完成的工作】\n" + "\n\n".join(parts)


def _build_doc_index(workdir: str, design_refs: list[str] | None = None, max_chars: int = 1500) -> str:
    """生成设计文档索引 + 参考文档索引（标题+行数/大小）"""
    parts = []
    total = 0

    # 1. 设计文档
    docs_dir = os.path.join(workdir, "docs", "design")
    if os.path.isdir(docs_dir):
        try:
            for fname in sorted(os.listdir(docs_dir)):
                if not fname.endswith((".md", ".yaml", ".yml")):
                    continue
                fpath = os.path.join(docs_dir, fname)
                try:
                    with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                        lines = f.readlines()
                    rel = f"docs/design/{fname}"
                    line = f"- {rel} ({len(lines)} 行)"
                    if total + len(line) > max_chars:
                        break
                    parts.append(line)
                    total += len(line)
                except OSError:
                    continue
        except Exception:
            pass

    # 2. 参考文档（用户上传）
    uploads_dir = os.path.join(workdir, "docs", "uploads")
    if os.path.isdir(uploads_dir):
        upload_parts = []
        try:
            for fname in sorted(os.listdir(uploads_dir)):
                fpath = os.path.join(uploads_dir, fname)
                if not os.path.isfile(fpath):
                    continue
                try:
                    size = os.path.getsize(fpath)
                    size_label = f"{size // 1024}KB" if size > 1024 else f"{size}B"
                    rel = f"docs/uploads/{fname}"
                    line = f"- {rel} ({size_label})"
                    if total + len(line) > max_chars:
                        break
                    upload_parts.append(line)
                    total += len(line)
                except OSError:
                    continue
        except Exception:
            pass
        if upload_parts:
            parts.append("")
            parts.append("【参考文档 — 用 Read 工具查看完整内容】")
            total += len(parts[-1])
            parts.extend(upload_parts)

    return "\n".join(parts) if parts else "(无设计文档)"


def _get_relevant_contract(task: dict, workdir: str, manifest=None) -> str:
    """按任务关键词提取相关的契约片段，而非塞入完整契约。"""
    description = task.get("description", "")
    task_name = task.get("name", "")

    # 提取关键词
    keywords = set()
    # 从 description 中提取中文表名/模型名（粗略策略：取连续中文字符串和驼峰/下划线命名）
    for token in re.findall(r'[\u4e00-\u9fff]{2,}|[A-Z][a-zA-Z]*|[a-z][a-z_]+', description):
        if len(token) >= 2:
            keywords.add(token)

    # 从 task_name 中也提取
    for token in re.findall(r'[\u4e00-\u9fff]{2,}|[A-Z][a-zA-Z]*|[a-z][a-z_]+', task_name):
        if len(token) >= 2:
            keywords.add(token)

    if not keywords:
        return ""

    # 尝试从 manifest 获取
    if manifest:
        try:
            snippet = manifest.get_snippet_for_task(task)
            if snippet:
                return f"\n【数据契约 — 必须严格遵守字段名定义】\n{snippet}\n"
        except Exception:
            pass

    # Fallback: 从 contract.md 中按关键词裁剪
    contract_path = os.path.join(workdir, "docs", "design", "contract.md")
    if not os.path.isfile(contract_path):
        return ""

    try:
        with open(contract_path, "r", encoding="utf-8", errors="replace") as f:
            full_contract = f.read()
    except OSError:
        return ""

    # 按段落（## 标题）裁剪：只保留标题或内容中包含关键词的段落
    sections = re.split(r'\n(?=## )', full_contract)
    relevant = [sections[0]] if sections else []  # 保留文件头
    for section in sections[1:]:
        # 检查标题和内容是否包含关键词
        header = section.split("\n")[0]
        if any(kw in header or kw in section[:500] for kw in keywords):
            relevant.append(section)

    if len(relevant) <= 1:
        return ""  # 没匹配到相关段落，不注入契约

    return f"\n【相关数据契约 — 必须严格遵守字段名定义】\n" + "\n".join(relevant) + "\n"


def _get_relevant_openapi(task: dict, workdir: str) -> str:
    """从 openapi.yaml 中提取与当前任务相关的 API 端点 schema。"""
    openapi_path = os.path.join(workdir, "docs", "design", "openapi.yaml")
    if not os.path.isfile(openapi_path):
        return ""

    import yaml

    try:
        with open(openapi_path, "r", encoding="utf-8") as f:
            spec = yaml.safe_load(f)
    except Exception:
        return ""

    if not spec or "paths" not in spec:
        return ""

    description = task.get("description", "").lower()
    task_name = task.get("name", "").lower()
    role = task.get("role_key", "")

    # 判断任务类型，决定注入哪些内容
    is_backend = any(k in role for k in ("backend", "architect", "full_stack", "dba"))
    is_frontend = any(k in role for k in ("frontend", "vue", "react", "ui"))

    schemas = spec.get("components", {}).get("schemas", {})
    parts: list[str] = []

    for path, path_def in spec.get("paths", {}).items():
        # 按关键词匹配：路径中的单词 或 operationId
        path_words = set(re.findall(r'[a-zA-Z_]+', path))
        matched = False

        for method in ("get", "post", "put", "delete", "patch"):
            if method not in path_def:
                continue
            op = path_def[method]
            op_id = op.get("operationId", "").lower()
            summary = op.get("summary", "").lower()

            # 检查任务描述中是否引用了这个路径
            if path in description or path.replace("/api/v1/", "") in description:
                matched = True
            elif any(w in description and len(w) > 3 for w in path_words):
                matched = True
            elif op_id and op_id in description:
                matched = True
            elif summary and any(w in summary for w in task_name.split() if len(w) > 2):
                matched = True

            if matched:
                parts.append(f"### {method.upper()} {path}")
                if summary:
                    parts.append(f"  摘要: {summary}")
                if op_id:
                    parts.append(f"  operationId: {op_id}")

                # 注入参数
                params = op.get("parameters", [])
                if params:
                    parts.append("  参数:")
                    for p in params:
                        parts.append(f"    - {p.get('name', '')}: {p.get('schema', {}).get('type', 'string')} ({p.get('in', 'query')})")

                # 注入 request body schema
                req_body = op.get("requestBody", {})
                if req_body:
                    content = req_body.get("content", {})
                    for ct, ct_def in content.items():
                        schema_ref = ct_def.get("schema", {}).get("$ref", "")
                        if schema_ref:
                            schema_name = schema_ref.split("/")[-1]
                            parts.append(f"  请求体: {schema_name}")
                            _inject_schema_definition(schema_name, schemas, parts)

                # 注入 response schema
                for status_code, resp in op.get("responses", {}).items():
                    content = resp.get("content", {})
                    for ct, ct_def in content.items():
                        schema_ref = ct_def.get("schema", {}).get("$ref", "")
                        if schema_ref:
                            schema_name = schema_ref.split("/")[-1]
                            parts.append(f"  响应 {status_code}: {schema_name}")
                            _inject_schema_definition(schema_name, schemas, parts)

                break  # 一个路径只输出一次

        if matched:
            parts.append("")

    if not parts:
        return ""

    header = "【OpenAPI 接口契约 — 路径和 Schema 必须与此完全一致】"
    if is_frontend:
        header = "【OpenAPI 接口契约 — 调用路径和响应结构必须与此一致，用于生成 TypeScript 类型】"

    return f"\n{header}\n" + "\n".join(parts) + "\n"


def _inject_schema_definition(
    schema_name: str, schemas: dict, parts: list[str]
) -> None:
    """将 schema 定义注入到 parts 中（最多展开一层引用）。"""
    schema_def = schemas.get(schema_name)
    if not schema_def:
        return

    properties = schema_def.get("properties", {})
    required = schema_def.get("required", [])

    parts.append(f"  Schema {schema_name}:")
    for prop_name, prop_def in properties.items():
        prop_type = prop_def.get("type", "object")
        ref = prop_def.get("$ref", "")
        if ref:
            ref_name = ref.split("/")[-1]
            parts.append(f"    - {prop_name}: {ref_name} {'[必需]' if prop_name in required else '[可选]'}")
        else:
            fmt = prop_def.get("format", "")
            type_str = f"{prop_type}" + (f"({fmt})" if fmt else "")
            desc = prop_def.get("description", "")
            req = " [必需]" if prop_name in required else ""
            parts.append(f"    - {prop_name}: {type_str}{req}" + (f" — {desc}" if desc else ""))


# 需要检查内容是否为空的源码扩展名
_SOURCE_EXTENSIONS = {".py", ".ts", ".tsx", ".js", ".jsx", ".vue", ".java", ".go", ".rs", ".rb", ".php"}


def _check_empty_source_files(workdir: str, files_written: list[str]) -> list[str]:
    """检查新建的源码文件是否为空或只有注释/占位符。"""
    empty = []
    for rel_path in files_written:
        ext = os.path.splitext(rel_path)[1].lower()
        if ext not in _SOURCE_EXTENSIONS:
            continue
        abs_path = os.path.join(workdir, rel_path)
        if not os.path.isfile(abs_path):
            continue
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read().strip()
            if not content:
                empty.append(rel_path)
                continue
            # 去掉注释行后检查是否为空
            lines = [
                line.strip() for line in content.splitlines()
                if line.strip()
                and not line.strip().startswith(("#", "//", "/*", "*", "'''", '"""', "<!--"))
                and line.strip() not in ("pass", "...", "TODO", "placeholder", "from . import *")
            ]
            if not lines:
                empty.append(rel_path)
        except OSError:
            pass
    return empty


def _check_target_files_accuracy(
    task_name: str,
    task: dict,
    files_written: list[str],
    files_edited: list[str],
) -> dict | None:
    """对比实际产出 vs 声明的 target_files，计算准确度。

    Returns:
        {"declared": N, "actual": N, "hit": N, "coverage": float, "precision": float, "drift_files": [...]}
        或 None（任务未声明 target_files）
    """
    declared = task.get("target_files", [])
    if not declared:
        return None

    # 标准化声明路径
    declared_set = {f.replace("\\", "/").strip() for f in declared if f}
    # 实际产出路径
    actual_set = set()
    for f in files_written:
        actual_set.add(f.replace("\\", "/").strip())
    for f in files_edited:
        actual_set.add(f.replace("\\", "/").strip())

    # 命中：声明的文件确实被创建/修改了
    hit = declared_set & actual_set
    # 遗漏：声明了但实际没产出
    missed = declared_set - actual_set
    # 超出：实际产出了但未声明
    unexpected = actual_set - declared_set

    coverage = len(hit) / len(declared_set) if declared_set else 0  # 声明覆盖率
    precision = len(hit) / len(actual_set) if actual_set else 0     # 产出精确度

    accuracy = {
        "declared": len(declared_set),
        "actual": len(actual_set),
        "hit": len(hit),
        "coverage": round(coverage, 2),
        "precision": round(precision, 2),
        "missed_files": sorted(missed)[:10],
        "unexpected_files": sorted(unexpected)[:10],
    }

    # 偏差告警
    if coverage < 0.7:
        logger.warning(
            f"[执行器] {task_name} target_files 准确度低: "
            f"声明 {len(declared_set)} 个文件，实际命中 {len(hit)} 个 "
            f"(覆盖率 {coverage:.0%})，遗漏: {sorted(missed)[:5]}"
        )
    elif unexpected:
        logger.info(
            f"[执行器] {task_name} 有 {len(unexpected)} 个未声明的产出文件: "
            f"{sorted(unexpected)[:5]}"
        )

    return accuracy


async def _get_db_task(db, company_id: str | int, task_name: str):
    from app.models.task import Task
    result = await db.execute(select(Task).where(Task.company_id == int(company_id), Task.name == task_name))
    return result.scalar_one_or_none()


def _classify_error(error) -> str:
    s = str(error).lower()
    if "timeout" in s or "timed out" in s:
        return "TIMEOUT"
    if "429" in s or "rate limit" in s:
        return "RATE_LIMIT"
    if "500" in s or "server error" in s:
        return "SERVER_ERROR"
    if "content_filter" in s or "content policy" in s or "refused" in s:
        return "CONTENT_FILTER"
    if "balance" in s or "insufficient" in s:
        return "INSUFFICIENT_BALANCE"
    if "cancel" in s:
        return "CANCELLED"
    return "UNKNOWN"


def _build_execution_report(task_name, task_data, claude_result, start_time, error=None) -> dict:
    """构建执行报告 JSON"""
    duration_ms = int((time.monotonic() - start_time) * 1000)
    report = {
        "task_name": task_name,
        "started_at": datetime.fromtimestamp(start_time, tz=timezone.utc).isoformat(),
        "duration_ms": duration_ms,
        "files_written": claude_result.get("files_written", []),
        "files_edited": claude_result.get("files_edited", []),
        "cost_usd": claude_result.get("cost_usd", 0),
        "claude_turns": claude_result.get("num_turns", 0),
        "claude_session_id": claude_result.get("session_id", ""),
        "token_usage": {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "llm_calls": claude_result.get("num_turns", 0),
        },
    }
    if error:
        report["error"] = error
        report["error_type"] = _classify_error(error)
    return report


# ── 核心：通过 Claude Code 执行任务 ──────────────────────


async def _execute_single_task(
    task, company_id, results, errors,
    workdir="", cancel_event=None, task_summaries=None, manifest=None,
):
    """执行单个任务：DB 操作 + Claude Code 子进程"""
    task_name = task.get("name", "unknown")
    description = task.get("description", "")
    design_refs = task.get("design_refs", [])
    depends_on = task.get("depends_on", [])
    task_start_time = time.monotonic()

    logger.info(f"[执行器] 任务: {task_name} | workdir='{workdir}'")

    # ── Phase 1: DB 操作（获取/更新任务状态）──
    from app.database import async_session

    feedback = ""
    error_hint = ""

    async with async_session() as db:
        db_task = await _get_db_task(db, company_id, task_name)
        if not db_task:
            logger.warning(f"[执行器] 任务不存在: {task_name}")
            errors[task_name] = "任务不存在"
            return

        if db_task.status in ("cancelled", "superseded", "done"):
            logger.info(f"[执行器] 跳过已完成/取消的任务: {task_name} (status={db_task.status})")
            return

        db_task.status = "running"
        await db.commit()

        # 读取 feedback 和 error_hint
        feedback = db_task.feedback or ""
        error_hint = db_task.error_message or ""

    # 检查取消信号
    if cancel_event and cancel_event.is_set():
        logger.info(f"[执行器] 任务 {task_name} 已取消，回滚 DB status")
        # 回滚 running → pending，避免泄漏
        async with async_session() as _rollback_db:
            _rb_task = await _get_db_task(_rollback_db, company_id, task_name)
            if _rb_task and _rb_task.status == "running":
                _rb_task.status = "pending"
                await _rollback_db.commit()
        return

    # ── Phase 2: 构建上下文（轻量）──
    # Claude Code 自带 Glob/Grep/Read，不需要项目树和文件索引
    # 只提供设计文档路径、契约、依赖摘要作为方向引导
    desc_len = len(description)
    is_simple_task = desc_len < 200

    # 契约片段：按任务关键词裁剪
    contract_text = _get_relevant_contract(task, workdir, manifest)

    # OpenAPI schema 片段：注入相关端点的请求/响应定义
    openapi_text = _get_relevant_openapi(task, workdir)

    # 构建 Claude Code 的 prompt
    context_parts = []

    if is_simple_task:
        # 简单任务：只提供契约片段，不加文档索引和依赖摘要
        if contract_text:
            context_parts.append(contract_text)
        if openapi_text:
            context_parts.append(openapi_text)
    else:
        # 复杂任务：完整上下文
        # 全局项目结构（PROJECT_CONTEXT.md 由 graph.py 在首轮执行前生成）
        context_parts.append("【项目全局上下文 — 用 Read 查看 PROJECT_CONTEXT.md 了解项目文件结构、模块组织、已注册适配器、Store 使用情况等】")
        doc_index = _build_doc_index(workdir, design_refs)
        if doc_index and "(无设计文档" not in doc_index:
            context_parts.append(f"【设计文档 — 用 Read 查看完整内容】\n{doc_index}")
        if openapi_text:
            context_parts.append(openapi_text)
        if contract_text:
            context_parts.append(contract_text)
        # 上游依赖摘要
        if task_summaries and depends_on:
            dep_context = _build_dependency_context(task_name, depends_on, task_summaries)
            if dep_context:
                context_parts.append(dep_context)

    context_block = "\n".join(context_parts) if context_parts else ""

    # 技术栈约束：从 docs/design/tech-stack.md 注入强制约束
    tech_stack_constraint = ""
    if workdir:
        try:
            from app.core.tech_stack import parse_tech_stack_from_file, build_tech_stack_constraint_block
            ts_path = os.path.join(workdir, "docs", "design", "tech-stack.md")
            ts = parse_tech_stack_from_file(ts_path)
            if ts:
                tech_stack_constraint = build_tech_stack_constraint_block(ts)
        except Exception as e:
            logger.warning(f"[执行器] 技术栈约束解析失败: {e}")

    # 构建目标文件约束
    target_files = task.get("target_files", [])
    target_files_block = ""
    if target_files:
        target_files_block = (
            f"\n【目标文件范围 — 只创建/修改以下文件，不要超出范围】\n"
            + "\n".join(f"- {f}" for f in target_files)
            + "\n如果需要修改范围外的文件（如公共配置），用 Edit 工具修改而非 Write 重建。\n"
        )

    # 公共文件追加策略提示
    _SHARED_FILE_HINT = (
        "【公共文件处理规则】\n"
        "- __init__.py 等公共文件：只能用 Edit 追加 import 语句，禁止用 Write 覆写整个文件\n"
        "- 已由基建任务创建的文件（config.py、database.py 等）：只能用 Edit 修改，不要用 Write 重建\n"
        "- 如果需要注册新的路由/模型/模块，在对应 __init__.py 末尾追加 import 行\n"
    )

    # 进程安全规则：防止子任务杀掉宿主进程
    _PROCESS_SAFETY_RULES = (
        "【进程安全规则 — 违反将导致任务失败】\n"
        "你运行在一个由宿主服务管理的 worktree 中，宿主进程的存活至关重要。\n"
        "1. 禁止使用 taskkill、kill、pkill、killall 等命令杀死任何进程\n"
        "2. 禁止使用 netstat + taskkill 组合来释放端口\n"
        "3. 禁止启动 uvicorn/webpack/vite 等长期运行的 dev server（除非使用 run_in_background: true）\n"
        "4. 如果需要测试 HTTP 接口，直接用 curl 发起请求，不要启动整个服务\n"
        "5. 如果必须启动临时服务，使用 9000-9999 范围内的端口，绝不使用 8000、5173、3000\n"
        "6. 如果发现端口被占用，跳过该测试步骤并在结果中说明，不要尝试释放端口\n"
    )

    claude_prompt = f"""请完成以下任务：

任务名称: {task_name}
描述: {description}
{context_block}
{tech_stack_constraint}
{target_files_block}
{_SHARED_FILE_HINT}
{_PROCESS_SAFETY_RULES}
【执行要求】
1. 先用 Read/Glob 查看已有文件，确认项目结构和接口签名
2. 用 Write 创建新文件，用 Edit 修改已有文件
3. 严格遵守数据契约中的字段名定义
4. 写完后在最后列出所有你创建和修改的文件路径
"""
    # 提前获取 role_key，后续 budget/turns 判断和自测提示都需要
    role_key = task.get("role_key", "")

    if feedback:
        claude_prompt += f"\n\n【用户反馈 — 请根据反馈修正】\n{feedback}"
    if error_hint:
        claude_prompt += f"\n\n【上次错误 — 请避免重复】\n{error_hint}"

    # 开发者自测要求（根据技术栈动态生成）
    if role_key in ("backend_dev", "frontend_dev"):
        try:
            from app.core.tech_stack import parse_tech_stack_from_file, build_self_test_hint
            ts_path = os.path.join(workdir, "docs", "design", "tech-stack.md") if workdir else ""
            ts = parse_tech_stack_from_file(ts_path) if ts_path else None
            self_test_text = build_self_test_hint(ts, role_key) if ts else ""
        except Exception:
            self_test_text = ""

        if self_test_text:
            claude_prompt += f"\n\n【自测要求】\n{self_test_text}"
        else:
            claude_prompt += (
                "\n\n【自测要求】\n"
                "代码编写完成后，请执行以下自测确保代码可以正常运行：\n"
                "- 确保代码无编译/语法错误\n"
                "- 创建对应的测试文件并编写测试用例（至少 3 个：正常流程、参数校验、边界条件）\n"
                "- 运行测试并报告结果\n"
                "- 确保代码符合项目规范\n"
                "- 发现的问题请直接修复\n"
            )

    # 集成测试角色的专属指导
    if role_key == "integration_tester":
        claude_prompt += (
            "\n\n【集成测试执行规则】\n"
            "1. 绝对不要启动长期服务进程（uvicorn/npm run dev/mvn spring-boot:run 等），用 curl 或对应语言的测试工具替代\n"
            "2. 绝对不要使用 taskkill / kill 杀进程，如果端口被占用就跳过并记录\n"
            "3. 如需临时启动服务进行端到端测试，必须使用 9000-9999 范围内的端口\n"
            "4. 测试策略：优先使用项目技术栈对应的测试框架直接调用（如 Java 用 MockMvc，Python 用 TestClient）\n"
            "5. 前端测试：优先用 npx vitest run 进行组件测试，不要启动 dev server\n"
            "6. 数据库测试：使用独立的测试数据库，不要操作生产数据库\n"
            "7. 所有测试结果以文件形式输出，不要依赖终端交互\n"
        )

    # 前端页面集成任务的专属指导
    if role_key == "frontend_senior" and "集成" in task_name and "前端" in task_name:
        claude_prompt += (
            "\n\n【前端页面集成要求】\n"
            "1. 必须先用 Read 阅读所有已有的组件文件（components/ 目录下），了解每个组件的 props、emits、功能\n"
            "2. 必须先用 Read 阅读 stores/ 和 composables/ 目录下的文件，了解状态管理和业务逻辑\n"
            "3. 必须先用 Read 阅读 docs/design/architecture.md 的前端部分，了解预期的页面布局\n"
            "4. 页面组件必须实际导入并使用所有功能组件，不能留任何占位符（如 '待实现'、'placeholder'）\n"
            "5. 组件间的数据流必须通过 props/emits 或 store 连接，确保交互可用\n"
            "6. 完成后运行 npx vue-tsc --noEmit（或 tsc --noEmit）验证类型正确\n"
            "7. 完成后运行 npm run build 验证构建成功\n"
        )

    # backend_senior 安全基建任务的安全模板参考（根据技术栈动态生成）
    if role_key == "backend_senior" and "安全" in task_name:
        try:
            from app.core.tech_stack import parse_tech_stack_from_file, build_security_hint
            ts_path = os.path.join(workdir, "docs", "design", "tech-stack.md") if workdir else ""
            ts = parse_tech_stack_from_file(ts_path) if ts_path else None
            if ts:
                security_hint = build_security_hint(ts)
            else:
                security_hint = ""
        except Exception:
            security_hint = ""

        if security_hint:
            claude_prompt += f"\n\n【安全模板参考】\n{security_hint}\n"
        else:
            claude_prompt += (
                "\n\n【安全模板参考】\n"
                "- API Key 认证：实现认证中间件/过滤器，支持可选认证\n"
                "- CORS：仅允许配置的 origin，不要用通配符\n"
                "- 输入校验：所有 API 参数使用对应的验证机制\n"
                "- 密钥脱敏：日志和 API 响应中敏感信息必须脱敏\n"
                "- .env.example 列出所有环境变量，不包含真实密钥值\n"
            )

    # ── Phase 3: 调用 Claude Code ──
    # 按 description 长度和角色分配预算
    desc_len = len(description)
    _NO_TIMEOUT = 7200  # 2小时，让 API 自己控制时序
    if task.get("_is_scaffolding") or task.get("_is_docs"):
        budget, turns, task_timeout = 3.0, 25, _NO_TIMEOUT
    elif role_key == "integration_tester":
        budget, turns, task_timeout = 8.0, 65, _NO_TIMEOUT
    elif role_key == "test_writer":
        budget, turns, task_timeout = 2.0, 20, _NO_TIMEOUT
    elif role_key == "backend_senior" or role_key == "frontend_senior":
        # 前端页面集成任务需要读取大量组件文件，给更高预算
        if "集成" in task_name and "前端" in task_name:
            budget, turns, task_timeout = 5.0, 40, _NO_TIMEOUT
        else:
            budget, turns, task_timeout = 3.0, 25, _NO_TIMEOUT
    elif task.get("_is_bug_fix"):
        budget, turns, task_timeout = 3.0, 30, _NO_TIMEOUT
    elif desc_len < 200:
        budget, turns, task_timeout = 1.5, 15, _NO_TIMEOUT
    elif desc_len < 500:
        budget, turns, task_timeout = 2.5, 30, _NO_TIMEOUT
    else:
        budget, turns, task_timeout = 3.0, 40, _NO_TIMEOUT

    # ── 从 Role 表读取模型配置 ──
    model_name = "glm-5-turbo"  # 默认值（完整模型ID，CLI 可解析）
    async with async_session() as _role_db:
        try:
            from app.models.company import Role
            _role_result = await _role_db.execute(
                select(Role).where(Role.role_key == task.get("role_key"))
            )
            _role = _role_result.scalar_one_or_none()
            if _role and _role.model_name:
                model_name = _role.model_name
        except Exception as e:
            logger.debug(f"[执行器] 读取角色模型配置失败，使用默认: {e}")

    logger.info(f"[执行器] prompt 摘要: {task_name} | model={model_name} | budget=${budget} | max_turns={turns} | "
                f"prompt_len={len(claude_prompt)} | context_parts={len(context_parts)} | "
                f"feedback={'有' if feedback else '无'} | error_hint={'有' if error_hint else '无'}")

    try:
        claude_result = await run_claude_task_with_worktree(
            prompt=claude_prompt,
            workdir=workdir,
            task_name=task_name,
            max_turns=turns,
            tools="Read,Edit,Write",
            model=model_name,
            max_budget_usd=budget,
            timeout=task_timeout,
        )

        # 检查是否为错误/超时结果
        if claude_result.get("is_error", False):
            error_msg = claude_result["result"]
            logger.error(f"[执行器] 任务失败 {task_name}: is_error=True | result={error_msg[:500]}")
            raise RuntimeError(error_msg)

        # 空壳快速失败：模型未真正响应（1轮，$0.00，无文件产出）
        _result_text = claude_result.get("result", "")
        _cost = claude_result.get("cost_usd", 0)
        _turns = claude_result.get("num_turns", 0)
        _files_written = claude_result.get("files_written", [])
        _files_edited = claude_result.get("files_edited", [])
        # 免除无文件任务：审查/分析/文档类角色正常情况下不写文件
        _no_file_roles = {"code_reviewer", "devops_writer", "test_writer", "integration_tester"}
        _is_no_file_role = task.get("role_key", "") in _no_file_roles or task.get("_is_docs")
        if _turns <= 1 and _cost == 0 and not _files_written and not _files_edited:
            if _is_no_file_role and len(_result_text.strip()) >= 50:
                # 审查/文档任务有文本输出即可，不判为无响应
                logger.info(f"[执行器] 任务 {task_name} 无文件产出但有文本输出 ({len(_result_text)}字符)，视为正常")
            else:
                logger.warning(f"[执行器] 任务 {task_name} 疑似模型无响应（1轮/$0/无文件），快速失败")
                raise RuntimeError(f"模型无响应：仅 {_turns} 轮，费用 ${_cost:.4f}，无文件产出。模型可能不兼容或 API 错误。")

        result_text = claude_result["result"]
        files_written = claude_result["files_written"]
        files_edited = claude_result["files_edited"]

        # result 为空时的详细诊断
        if not result_text or len(result_text.strip()) == 0:
            logger.warning(
                f"[执行器] 任务 {task_name} result 为空! | turns={_turns} | cost=${_cost:.4f} | "
                f"written={len(files_written)} | edited={len(files_edited)} | "
                f"num_turns={claude_result.get('num_turns')} | duration={claude_result.get('duration_ms')}ms"
            )

        # 检测空文件：新建的 .py/.ts 等源码文件如果为空，说明任务未真正执行
        empty_files = _check_empty_source_files(workdir, files_written)
        if empty_files and not files_edited and len(result_text.strip()) < 200:
            logger.warning(f"[执行器] 任务 {task_name} 创建了空文件且无实质输出: {empty_files}")
            raise RuntimeError(f"任务产出为空壳：新建了 {len(empty_files)} 个空文件（{', '.join(empty_files[:5])}），无实际代码。")

        # ── target_files 准确度追踪 ──
        target_files_accuracy = _check_target_files_accuracy(
            task_name, task, files_written, files_edited
        )

        # ── 产出文件数检测 ──
        total_files = len(files_written) + len(files_edited)
        if total_files > 20:
            logger.warning(
                f"[执行器] 任务 {task_name} 产出文件数异常: "
                f"{len(files_written)} 新建 + {len(files_edited)} 编辑 = {total_files} 个（建议 ≤ 10）"
            )

        # 确保结果中有 <<<FILE:>>> 和 <<<EDIT:>>> 标记（checker 依赖）
        file_markers = ""
        for f in files_written:
            if f"<<<FILE:{f}>>>" not in result_text:
                file_markers += f"\n<<<FILE:{f}>>>"
        for f in files_edited:
            if f"<<<EDIT:{f}>>>" not in result_text:
                file_markers += f"\n<<<EDIT:{f}>>>"

        full_result = result_text + file_markers
        results[task_name] = full_result

        # 写摘要
        if task_summaries is not None:
            task_summaries[task_name] = _extract_task_summary(task_name, full_result)

        # 写 DB
        async with async_session() as db:
            db_task = await _get_db_task(db, company_id, task_name)
            if db_task:
                db_task.status = "done"
                db_task.result = str(full_result) if not isinstance(full_result, str) else full_result
                db_task.completed_at = datetime.now()
                db_task.retry_count = 0
                db_task.feedback = None
                db_task.error_message = None
                db_task.error_type = None
                report = _build_execution_report(task_name, task, claude_result, task_start_time)
                if target_files_accuracy:
                    report["target_files_accuracy"] = target_files_accuracy
                db_task.execution_report = report
                await db.commit()
                _fire_and_forget(emit_task_updated(company_id, str(db_task.id), "done"))

        logger.info(f"[执行器] 任务 {task_name} 完成，结果长度: {len(full_result)} 字符")

    except Exception as e:
        error_msg = str(e)[:500]
        logger.error(f"[执行器] 任务 {task_name} 执行失败: {error_msg}")
        errors[task_name] = error_msg

        async with async_session() as db:
            db_task = await _get_db_task(db, company_id, task_name)
            if db_task:
                db_task.status = "failed"
                db_task.error_message = error_msg
                db_task.error_type = _classify_error(e)
                report = _build_execution_report(task_name, task, {"result": "", "files_written": [], "files_edited": [], "cost_usd": 0, "duration_ms": 0, "num_turns": 0, "session_id": ""}, task_start_time, error=error_msg)
                db_task.execution_report = report
                await db.commit()
                _fire_and_forget(emit_task_updated(company_id, str(db_task.id), "failed"))


def _fire_and_forget(coro):
    """异步执行，忽略错误"""
    async def _wrapper():
        try:
            await coro
        except Exception:
            pass
    asyncio.create_task(_wrapper())


# ── 主节点 ──────────────────────────────────────────────────


def _get_execution_mode() -> str:
    """从 config.yaml 读取任务执行模式：parallel 或 serial"""
    try:
        import yaml
        config_path = os.path.join(os.path.dirname(__file__), "..", "..", "config.yaml")
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f)
        mode = cfg.get("workflow", {}).get("execution_mode", "parallel")
        return mode if mode in ("parallel", "serial") else "parallel"
    except Exception:
        return "parallel"


async def executor_node(state: CompanyState) -> CompanyState:
    """执行就绪任务，支持并行/串行模式（由 config.yaml 的 execution_mode 控制）"""
    ready_tasks = state.get("_ready_tasks", [])
    if not ready_tasks:
        return state

    results = dict(state.get("results", {}))
    errors = dict(state.get("errors", {}))
    company_id = state.get("company_id", "")

    # 构建已完成任务的摘要
    task_summaries: dict[str, str] = {}
    for tname, result in results.items():
        if isinstance(result, str) and result:
            task_summaries[tname] = _extract_task_summary(tname, result)

    workdir = state.get("workdir", "")
    cancel_event = state.get("_cancel_event")

    # 加载 manifest 传递给子任务
    manifest = state.get("_manifest")

    execution_mode = _get_execution_mode()

    # ── 集成测试始终串行执行（防止 Bash 子进程破坏共享环境或抢占端口）──
    _HEAVY_TASKS = {"integration_tester"}
    heavy_tasks = [t for t in ready_tasks if t.get("role_key") in _HEAVY_TASKS]
    normal_tasks = [t for t in ready_tasks if t.get("role_key") not in _HEAVY_TASKS]

    if execution_mode == "serial" or not normal_tasks or heavy_tasks:
        # 全部串行：serial 模式 / 只有重型任务 / 混合任务
        _exec_list = heavy_tasks + normal_tasks if heavy_tasks else ready_tasks
        logger.info(f"[执行器] 串行执行 {len(_exec_list)} 个任务: {[t['name'] for t in _exec_list]}")
        for task in _exec_list:
            if cancel_event and cancel_event.is_set():
                break
            await _execute_single_task(
                task, company_id, results, errors,
                workdir=workdir, cancel_event=cancel_event,
                task_summaries=task_summaries,
                manifest=manifest,
            )
    else:
        # 并行执行普通任务（重型任务已过滤到串行分支）
        logger.info(f"[执行器] 并行执行 {len(normal_tasks)} 个任务: {[t['name'] for t in normal_tasks]}")
        await asyncio.gather(*[
            _execute_single_task(
                task, company_id, results, errors,
                workdir=workdir, cancel_event=cancel_event,
                task_summaries=task_summaries,
                manifest=manifest,
            )
            for task in normal_tasks
        ])

    state["_just_executed_tasks"] = [t["name"] for t in ready_tasks]
    state["results"] = results
    state["errors"] = errors
    state.pop("_ready_tasks", None)
    state["updated_at"] = datetime.now().isoformat()
    return state
