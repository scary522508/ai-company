"""Decomposer 节点 - 系统设计文档 + 任务拆解 + 依赖图

通过 Claude Code 子进程完成（单次调用）：
  同时生成 DESIGN.md + 拆解为具体开发任务（JSON）
"""
import json
import logging
import os
import re
from datetime import datetime

from app.core.claude_runner import run_claude_task
from app.core.state import CompanyState

logger = logging.getLogger(__name__)


def _generate_fallback_tasks(requirement: str, design_content: str, design_sections: list[str]) -> list[dict]:
    """当 LLM JSON 解析全部失败时，从设计文档段落生成基础 fallback 任务。

    比单个「整体开发」好：至少拆成后端/前端/测试/运维，有并行机会。
    """
    # 检测设计文档中是否有前后端相关的段落
    has_backend = any(kw in design_content.lower() for kw in ("backend", "api", "数据库", "接口", "后端", "fastapi", "flask"))
    has_frontend = any(kw in design_content.lower() for kw in ("frontend", "页面", "组件", "前端", "react", "vue", "ui"))

    tasks = []

    if has_backend:
        tasks.append({
            "name": "后端整体开发",
            "role_key": "backend_dev",
            "depends_on": [],
            "description": requirement + "\n\n注意：这是 fallback 任务（LLM 拆解失败），请参考 docs/design/ 下的设计文档完成所有后端开发工作。",
            "design_refs": [],
            "target_files": [],
        })

    if has_frontend:
        tasks.append({
            "name": "前端整体开发",
            "role_key": "frontend_dev",
            "depends_on": [],
            "description": requirement + "\n\n注意：这是 fallback 任务（LLM 拆解失败），请参考 docs/design/ 下的设计文档完成所有前端开发工作。",
            "design_refs": [],
            "target_files": [],
        })

    # 如果设计文档没有明确的前后端区分，或者两者都没有，使用原始的「整体开发」
    if not tasks:
        tasks.append({
            "name": "整体开发",
            "role_key": "backend_dev",
            "depends_on": [],
            "description": requirement,
            "design_refs": [],
            "target_files": [],
        })

    return tasks


# ── JSON 提取工具 ──────────────────────────────────────────────


def _collect_json_candidates(text: str) -> list[str]:
    """从 LLM 输出中提取所有可能的 JSON 文本片段。

    返回候选列表，按优先级排序：原始文本 → 各代码块。
    """
    candidates = [text]

    # 提取所有 ```...``` 代码块
    block_pattern = re.compile(r'```(?:[a-zA-Z]*)?\s*\n(.*?)```', re.DOTALL)
    for match in block_pattern.finditer(text):
        candidates.append(match.group(1))

    return candidates


def _try_parse_json(text: str) -> list[dict] | None:
    """尝试直接解析 JSON 文本，返回 list[dict] 或 None。"""
    try:
        result = json.loads(text)
        if isinstance(result, list):
            return result
    except (json.JSONDecodeError, ValueError):
        pass
    return None


def _extract_bracket_array(text: str) -> str | None:
    """从文本中提取第一个完整的 [...] JSON 数组片段。

    逐字符解析，跳过字符串内的括号，返回子字符串或 None。
    """
    bracket_match = re.search(r'\[\s*\{', text)
    if not bracket_match:
        return None
    start = bracket_match.start()
    depth = 0
    end = start
    in_string = False
    escape = False
    for i, ch in enumerate(text[start:], start):
        if escape:
            escape = False
            continue
        if ch == '\\' and in_string:
            escape = True
            continue
        if ch == '"' and not escape:
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch == '[':
            depth += 1
        elif ch == ']':
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    if end > start:
        return text[start:end]
    return None


def _repair_json(text: str) -> str:
    """修复常见 JSON 格式问题：尾部逗号、// 注释、非法转义。"""
    # 移除 // 行注释（仅限行内，不影响 URL 中的 //）
    text = re.sub(r'(?<!:)//.*$', '', text, flags=re.MULTILINE)
    # 移除 ] 前的尾部逗号
    text = re.sub(r',\s*]', ']', text)
    # 移除 } 前的尾部逗号
    text = re.sub(r',\s*}', '}', text)
    # 修复非法转义：JSON 只允许 \" \\ \/ \b \f \n \r \t \uXXXX
    # 将其他 \X 替换为 X（如 \' → '，\@ → @）
    def _fix_bad_escape(match):
        escaped = match.group(1)
        valid_escapes = {'"', '\\', '/', 'b', 'f', 'n', 'r', 't'}
        if escaped in valid_escapes:
            return match.group(0)  # 保留合法转义
        if escaped == 'u':
            return match.group(0)  # \uXXXX 保留
        return escaped  # 非法转义：去掉反斜杠

    text = re.sub(r'\\([^"\\/bfnrtu])', _fix_bad_escape, text)
    return text


def _try_loose_parse(text: str) -> list[dict] | None:
    """宽松解析：逐个提取 JSON 对象并尝试解析，跳过无法解析的对象。

    适用于 LLM 输出的 JSON 数组中某些对象包含未转义双引号的情况。
    策略：找到所有 "name": "..." 模式开头的对象，逐个尝试解析。
    """
    if not text or not text.strip():
        return None

    # 找到数组开始位置
    arr_start = text.find('[{')
    if arr_start < 0:
        arr_start = text.find('[\n{')
    if arr_start < 0:
        return None

    text = text[arr_start:]  # 去掉数组前的内容

    # 策略：尝试用不同级别的宽松替换后整体解析
    # 级别1: 把 description 中看起来像代码片段的双引号替换为中文引号
    # 匹配 "description": " 后面到 "role_key" 或 "depends_on" 之间的内容
    def _replace_inner_quotes(t: str) -> str:
        """将 description 值中的裸双引号替换为中文引号。"""
        result = []
        i = 0
        n = len(t)
        while i < n:
            # 查找 "description": " 或 "name": " 等已知 key
            # 对于这些已知的长文本字段，做引号修复
            match = re.search(r'"(?:description)"\s*:\s*"', t[i:])
            if not match:
                result.append(t[i:])
                break

            end_of_key = i + match.end()
            result.append(t[i:end_of_key])

            # 现在需要找到这个字符串值的结束位置
            # 策略：逐字符扫描，用启发式判断字符串结束
            pos = end_of_key
            while pos < n:
                ch = t[pos]
                if ch == '\\' and pos + 1 < n:
                    # 已有转义，跳过下一字符
                    result.append(t[pos:pos + 2])
                    pos += 2
                    continue
                if ch == '"':
                    # 判断是否为字符串结束：后面应该跟着 , } ] 或空白+,}]
                    rest = t[pos + 1:].lstrip()
                    if not rest:
                        result.append('"')
                        pos += 1
                        break
                    if rest[0] in (',', '}', ']'):
                        result.append('"')
                        pos += 1
                        break
                    # 这是值内部的裸引号，替换为中文引号
                    result.append('\u201c')  # "
                    pos += 1
                    # 继续找配对的引号（简单处理：下一个 " 也替换）
                    while pos < n:
                        ch2 = t[pos]
                        if ch2 == '\\' and pos + 1 < n:
                            result.append(t[pos:pos + 2])
                            pos += 2
                            continue
                        if ch2 == '"':
                            rest2 = t[pos + 1:].lstrip()
                            if not rest2 or rest2[0] in (' ', ',', '}', ']', '\n', '\r'):
                                # 可能是真正的结束引号，不替换
                                break
                            result.append('\u201d')  # "
                            pos += 1
                            break
                        result.append(ch2)
                        pos += 1
                    continue
                result.append(ch)
                pos += 1
            i = pos
        return ''.join(result)

    # 尝试宽松替换后解析
    replaced = _replace_inner_quotes(text)
    try:
        result = json.loads(replaced)
        if isinstance(result, list) and len(result) > 0:
            return result
    except (json.JSONDecodeError, ValueError):
        pass

    # 级别2: 更激进 — 把所有连续双引号对内的双引号替换（在 JSON key-value 之外）
    # 先去掉数组标记，按 },{ 分割为单独对象尝试
    inner = text.strip()
    if inner.startswith('['):
        inner = inner[1:]
    if inner.endswith(']'):
        inner = inner[:-1]

    objects = re.split(r'\},\s*\{', inner)
    parsed = []
    for idx, obj in enumerate(objects):
        if idx == 0 and not obj.startswith('{'):
            obj = '{' + obj
        if idx == len(objects) - 1 and not obj.endswith('}'):
            obj = obj + '}'
        if not obj.startswith('{'):
            obj = '{' + obj
        if not obj.endswith('}'):
            obj = obj + '}'

        try:
            item = json.loads(obj)
            parsed.append(item)
        except (json.JSONDecodeError, ValueError):
            # 对单个对象做宽松替换再试
            replaced_obj = _replace_inner_quotes(obj)
            try:
                item = json.loads(replaced_obj)
                parsed.append(item)
            except (json.JSONDecodeError, ValueError):
                logger.warning(f"[DECOMPOSER] 宽松解析跳过对象 {idx}: {obj[:100]}...")

    if parsed:
        logger.info(f"[DECOMPOSER] 宽松解析成功: {len(parsed)} 个任务 (原始约 {len(objects)} 个)")
        return parsed

    return None


def _try_fix_unescaped_quotes(text: str) -> list[dict] | None:
    """修复 description 字段中未转义的双引号。

    LLM 常在 JSON 的 description 值里直接写 "执行中..." 等含引号文本，
    导致 JSON 解析失败。策略：
    1. 逐字符扫描，在 "description": " 之后找到 description 的内容
    2. 将内容中不在转义位置的 " 替换为 \"
    """
    if not text or '"description"' not in text:
        return None

    # 尝试用正则按 "key": "value" 模式重写 description 的值
    # 策略：逐对象拆分，对每个对象的 description 值做引号转义

    # 简化方案：把中文引号和可能引起问题的 ASCII 引号全部转义
    # 但只针对 description 字段值内部

    fixed = _escape_description_quotes(text)
    if fixed is None:
        return None

    result = _try_parse_json(fixed)
    if result is not None:
        return result

    # 再尝试截断修复
    result = _try_truncate_repair(fixed)
    return result


def _escape_description_quotes(text: str) -> str | None:
    """对 JSON 文本中 description 字段的值进行引号转义修复。

    核心思路：逐字符扫描，跟踪当前是否在 description 值字符串内部，
    将内部的裸 " 替换为 \"。
    """
    result = []
    i = 0
    n = len(text)

    while i < n:
        # 查找 "description": " 模式
        match = re.search(r'"description"\s*:\s*"', text[i:])
        if not match:
            result.append(text[i:])
            break

        # 追加匹配前的内容（包含 key 和冒号后的起始引号）
        end_of_key = i + match.end()
        result.append(text[i:end_of_key])

        # 现在扫描 description 的值，逐字符处理
        pos = end_of_key  # 指向起始引号后的第一个字符
        depth = 0  # 跟踪嵌套的 { }

        while pos < n:
            ch = text[pos]
            if ch == '\\':
                # 已经转义了，保留原样（跳过下一个字符）
                result.append(text[pos:pos + 2])
                pos += 2
                continue
            if ch == '"':
                # 可能是字符串结束。判断是否真的是结束：
                # 看后面跟着的字符，如果是 , } ] \n 且缩进合理，则认为是结束
                rest = text[pos + 1:].lstrip()
                if rest and rest[0] in (',', '}', ']'):
                    # 这是真正的字符串结束引号
                    result.append('"')
                    pos += 1
                    break
                elif not rest:
                    # 文件末尾
                    result.append('"')
                    pos += 1
                    break
                else:
                    # 这是值内部的裸引号，需要转义
                    result.append('\\"')
                    pos += 1
                    continue
            # 普通字符
            result.append(ch)
            pos += 1

        i = pos

    return ''.join(result)


def _extract_json_tasks(text: str) -> list[dict] | None:
    """从 LLM 输出中健壮提取 JSON 任务数组。

    尝试多种策略：
    1. 收集所有候选（原始文本 + 代码块）
    2. 对每个候选依次尝试：直接解析 → 修复后解析 → 括号提取 → 括号提取+修复 → 截断修复
    3. 全部失败时记录日志并保存诊断文件
    """
    candidates = _collect_json_candidates(text)

    for candidate in candidates:
        # 策略1：直接解析
        result = _try_parse_json(candidate)
        if result is not None:
            return result

        # 策略2：修复后解析（尾部逗号、注释、非法转义）
        repaired = _repair_json(candidate)
        result = _try_parse_json(repaired)
        if result is not None:
            return result

        # 策略2.5：修复未转义双引号（description 中的 SQL/代码片段含双引号）
        result = _try_fix_unescaped_quotes(candidate)
        if result is not None:
            logger.info(f"[DECOMPOSER] 未转义引号修复成功，提取到 {len(result)} 个任务")
            return result

        # 策略3：括号提取
        bracket_text = _extract_bracket_array(candidate)
        if bracket_text is not None:
            result = _try_parse_json(bracket_text)
            if result is not None:
                return result

            # 策略4：括号提取 + 修复
            result = _try_parse_json(_repair_json(bracket_text))
            if result is not None:
                return result

            # 策略4.5：修复 description 内未转义的双引号
            result = _try_fix_unescaped_quotes(bracket_text)
            if result is not None:
                logger.info(f"[DECOMPOSER] 未转义引号修复成功，提取到 {len(result)} 个任务")
                return result

            # 策略5：截断修复
            result = _try_truncate_repair(bracket_text)
            if result is not None:
                logger.info(f"[DECOMPOSER] JSON 截断修复成功，提取到 {len(result)} 个任务")
                return result
        else:
            # bracket 提取失败 → JSON 可能被截断（没有闭合 ]）
            # 直接对候选文本尝试截断修复
            if '[{' in candidate or '[\n{' in candidate:
                result = _try_truncate_repair(candidate)
                if result is not None:
                    logger.info(f"[DECOMPOSER] 直接截断修复成功，提取到 {len(result)} 个任务")
                    return result

        # 策略6：宽松解析（逐对象提取，替换裸双引号为中文引号）
        result = _try_loose_parse(candidate)
        if result is not None:
            logger.info(f"[DECOMPOSER] 宽松解析成功，提取到 {len(result)} 个任务")
            return result

    # 全部失败：记录前 2000 字符
    logger.warning(
        f"[DECOMPOSER] JSON 解析全部失败，输入前 2000 字符:\n{text[:2000]!r}"
    )
    return None


def _try_truncate_repair(text: str) -> list[dict] | None:
    """尝试修复被截断的 JSON 数组。

    策略：从后往前找最后一个 '},' 或 '}' ，截断并补上 ']'
    """
    if not text or len(text) < 10:
        return None

    # 尝试多个截断点
    for pattern in ['},\n', '},\r\n', '}']:
        idx = text.rfind(pattern)
        if idx < 0:
            continue
        end = idx + len(pattern)
        # 去掉尾部的逗号（如果有）
        truncated = text[:end].rstrip().rstrip(',')
        truncated += '\n]'

        try:
            result = json.loads(truncated)
            if isinstance(result, list) and len(result) > 0:
                logger.info(
                    f"[DECOMPOSER] 截断修复: 原始 {len(text)} 字符 → "
                    f"截断到 {end} 字符，补 ']'，得到 {len(result)} 个任务"
                )
                return result
        except (json.JSONDecodeError, ValueError):
            continue

    return None


def _validate_and_warn_task_descriptions(tasks: list[dict]) -> list[dict]:
    """验证任务描述质量，对过于简短或模糊的描述记录警告。"""
    specific_indicators = (
        ".py", ".ts", ".vue", ".js", ".tsx", ".jsx",
        ".java", ".go", ".rs", ".rb", ".php", ".cs", ".kt", ".swift",
        "class ", "def ", "func ", "function ", "fn ", "public ",
        "/api/", "POST ", "GET ", "PUT ", "DELETE ",
        "CREATE TABLE", "schema", "interface", "struct ",
        "路由", "组件", "接口", "模型",
    )

    for task in tasks:
        desc = task.get("description", "")
        role = task.get("role_key", "")
        name = task.get("name", "")

        # 跳过基建任务和 pm/architect 任务
        if role not in ("backend_dev", "frontend_dev", "backend_senior", "frontend_senior"):
            continue
        if task.get("_is_scaffolding"):
            continue

        if len(desc) < 200:
            logger.warning(
                f"[DECOMPOSER] 任务「{name}」({role}) 描述过短 ({len(desc)} 字符)，"
                f"可能导致执行时效果不佳。建议至少 200 字符。"
            )

        has_specific = any(indicator in desc for indicator in specific_indicators)
        if not has_specific and len(desc) < 500:
            logger.warning(
                f"[DECOMPOSER] 任务「{name}」({role}) 描述缺少具体技术细节"
                f"（未提及文件路径、类名、API 端点等）。"
            )

    return tasks


# ── 并行冲突检测 ──────────────────────────────────────────────

# 并行冲突检测时排除的公共文件
_SHARED_FILES = frozenset({
    "__init__.py", "__init__.ts",
})


def _validate_and_fix_dependencies(tasks: list[dict]) -> list[dict]:
    """验证 depends_on 引用是否存在，尝试模糊匹配修复悬空引用。"""
    if not tasks:
        return tasks

    all_names = {t.get("name", "") for t in tasks if t.get("name")}
    fixed_count = 0

    for task in tasks:
        deps = task.get("depends_on", [])
        if not deps:
            continue
        new_deps = []
        for dep in deps:
            if dep in all_names:
                new_deps.append(dep)
                continue
            # 尝试模糊匹配：去掉标点/空格后比较
            dep_norm = re.sub(r'[\s\u3000：:，,、]', '', dep)
            matched = None
            for name in all_names:
                name_norm = re.sub(r'[\s\u3000：:，,、]', '', name)
                if dep_norm == name_norm:
                    matched = name
                    break
                # 包含匹配：dep 是 name 的子串（去掉标点后）
                if len(dep_norm) > 3 and dep_norm in name_norm:
                    matched = name
                    break
            if matched:
                new_deps.append(matched)
                if matched != dep:
                    fixed_count += 1
                    logger.info(f"[DECOMPOSER] 依赖修复: '{dep}' → '{matched}'")
            else:
                # 无法匹配，移除悬空依赖并警告
                logger.warning(f"[DECOMPOSER] 悬空依赖移除: 任务「{task.get('name')}」的 depends_on '{dep}' 不存在")
        task["depends_on"] = new_deps

    if fixed_count:
        logger.info(f"[DECOMPOSER] 依赖引用修复: 共修复 {fixed_count} 个悬空引用")
    return tasks


def _detect_cycles(tasks: list[dict]) -> None:
    """检测依赖图中的循环依赖（包括间接环），记录警告并断环。"""
    if not tasks:
        return

    dep_graph = {t.get("name", ""): set(t.get("depends_on", [])) for t in tasks if t.get("name")}
    all_names = set(dep_graph.keys())

    # 只保留存在的依赖
    for name in dep_graph:
        dep_graph[name] = dep_graph[name] & all_names

    # DFS 检测环
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {name: WHITE for name in all_names}
    cycles_found = []

    def dfs(node: str, path: list[str]) -> bool:
        color[node] = GRAY
        path.append(node)
        for dep in dep_graph.get(node, set()):
            if dep not in color:
                continue
            if color[dep] == GRAY:
                # 找到环
                cycle_start = path.index(dep)
                cycle = path[cycle_start:] + [dep]
                cycles_found.append(cycle)
                return True
            if color[dep] == WHITE:
                if dfs(dep, path):
                    return True
        path.pop()
        color[node] = BLACK
        return False

    for name in all_names:
        if color[name] == WHITE:
            dfs(name, [])

    if cycles_found:
        for cycle in cycles_found:
            logger.warning(f"[DECOMPOSER] 检测到循环依赖: {' → '.join(cycle)}")
            # 断环：移除环中最后一个依赖（最后一个节点 → 第一个节点）
            last_node = cycle[-2]  # 环描述的倒数第二个节点
            first_node = cycle[0]  # 环的起始节点
            if last_node in dep_graph and first_node in dep_graph[last_node]:
                dep_graph[last_node].discard(first_node)
                # 更新任务
                for t in tasks:
                    if t.get("name") == last_node:
                        old_deps = t.get("depends_on", [])
                        t["depends_on"] = [d for d in old_deps if d != first_node]
                        logger.info(f"[DECOMPOSER] 断环: 任务「{last_node}」移除对「{first_node}」的依赖")
                        break


def _warn_target_file_conflicts(tasks: list[dict]) -> None:
    """检查并行任务之间的 target_files 冲突，仅记录警告。"""
    # 构建依赖图
    all_names = {t.get("name") for t in tasks if t.get("name")}
    dep_graph: dict[str, set[str]] = {}
    for t in tasks:
        name = t.get("name", "")
        dep_graph[name] = set(t.get("depends_on", [])) & all_names

    # 收集每个任务的非公共 target_files
    task_files: dict[str, set[str]] = {}
    for t in tasks:
        name = t.get("name", "")
        raw = t.get("target_files", [])
        files = {f for f in raw if f not in _SHARED_FILES}
        task_files[name] = files

    # 检查无依赖关系的任务之间是否有文件冲突
    task_list = [t for t in tasks if t.get("name")]
    warned_pairs: set[frozenset[str]] = set()
    for i, t_a in enumerate(task_list):
        name_a = t_a["name"]
        files_a = task_files.get(name_a, set())
        if not files_a:
            continue
        for t_b in task_list[i + 1:]:
            name_b = t_b["name"]
            files_b = task_files.get(name_b, set())
            if not files_b:
                continue
            shared = files_a & files_b
            if not shared:
                continue
            # 检查是否有依赖关系
            if _has_dependency(name_a, name_b, dep_graph, all_names):
                continue
            pair = frozenset({name_a, name_b})
            if pair in warned_pairs:
                continue
            warned_pairs.add(pair)
            logger.warning(
                f"[DECOMPOSER] 并行冲突检测: 任务「{name_a}」和「{name_b}」"
                f"共享文件 {shared}，但无依赖关系，将被串行化执行"
            )


def _has_dependency(name_a: str, name_b: str, dep_graph: dict[str, set[str]], all_names: set[str]) -> bool:
    """递归检查 name_a 和 name_b 之间是否存在（直接或间接的）依赖关系。"""
    visited: set[str] = set()

    def _reachable(from_name: str, target: str) -> bool:
        if from_name == target:
            return True
        if from_name in visited:
            return False
        visited.add(from_name)
        for dep in dep_graph.get(from_name, set()):
            if _reachable(dep, target):
                return True
        return False

    # 检查 A 是否可达 B
    visited.clear()
    if _reachable(name_a, name_b):
        return True
    # 检查 B 是否可达 A
    visited.clear()
    if _reachable(name_b, name_a):
        return True
    return False


# 章节标题 → 文件名映射（用于拆分 DESIGN.md）
_SECTION_FILE_MAP = {
    "技术选型": "tech-stack.md",
    "系统架构": "architecture.md",
    "接口协议规范": "api-protocol.md",
    "数据库设计": "database.md",
    "API 接口清单": "api-list.md",
    "状态机定义": "state-machine.md",
    "扩展性设计": "extensibility.md",
    "非功能性设计": "non-functional.md",
    "部署方案": "deployment.md",
}

# 默认文件名列表（当匹配不到标题时按序号分配）
_DEFAULT_SECTION_NAMES = [
    "section-01.md", "section-02.md", "section-03.md", "section-04.md",
    "section-05.md", "section-06.md", "section-07.md", "section-08.md",
]

# 角色 → 默认关联的设计文档（所有任务都需要的通用文档）
_ROLE_BASE_DOCS = {
    "backend_dev": ["docs/design/tech-stack.md", "docs/design/architecture.md", "docs/design/database.md", "docs/design/api-protocol.md"],
    "frontend_dev": ["docs/design/tech-stack.md", "docs/design/architecture.md"],
    "backend_senior": ["docs/design/tech-stack.md", "docs/design/architecture.md", "docs/design/database.md"],
    "frontend_senior": ["docs/design/tech-stack.md", "docs/design/architecture.md"],
    "qa_engineer": ["docs/design/api-list.md", "docs/design/state-machine.md", "docs/design/architecture.md"],
    "test_writer": ["docs/design/api-list.md", "docs/design/api-protocol.md", "docs/design/contract.md", "docs/design/state-machine.md"],
    "code_reviewer": ["docs/design/api-protocol.md", "docs/design/contract.md", "docs/design/architecture.md"],
    "devops_writer": ["docs/design/tech-stack.md", "docs/design/deployment.md"],
}

# 任务名关键词 → 额外关联的设计文档
_TASK_KEYWORD_DOCS = {
    "数据库": ["docs/design/database.md"],
    "模型": ["docs/design/database.md"],
    "接口": ["docs/design/api-list.md", "docs/design/api-protocol.md"],
    "API": ["docs/design/api-list.md", "docs/design/api-protocol.md"],
    "认证": ["docs/design/api-protocol.md", "docs/design/state-machine.md"],
    "登录": ["docs/design/api-protocol.md", "docs/design/state-machine.md"],
    "权限": ["docs/design/api-protocol.md"],
    "前端": ["docs/design/architecture.md", "docs/design/tech-stack.md"],
    "页面": ["docs/design/architecture.md"],
    "组件": ["docs/design/architecture.md", "docs/design/tech-stack.md"],
    "路由": ["docs/design/architecture.md"],
    "测试": ["docs/design/api-list.md", "docs/design/state-machine.md"],
    "部署": ["docs/design/deployment.md", "docs/design/tech-stack.md"],
    "状态": ["docs/design/state-machine.md"],
}


def _auto_assign_design_refs(task: dict, design_sections: list[dict]) -> list[str]:
    """当 LLM 未输出 design_refs 时，根据 role_key 和任务名自动关联设计文档。"""
    if not design_sections:
        return []

    available_files = {s["file"] for s in design_sections}

    role_key = task.get("role_key", "backend_dev")
    task_name = task.get("name", "")
    description = task.get("description", "")

    # 收集候选文档（完整路径）
    candidates = set()

    # 1. 角色基础文档
    for doc in _ROLE_BASE_DOCS.get(role_key, []):
        candidates.add(doc)

    # 2. 任务名关键词匹配
    for keyword, docs in _TASK_KEYWORD_DOCS.items():
        if keyword in task_name or keyword in description:
            candidates.update(docs)

    # 3. 交集过滤：只返回实际存在的设计文档
    return [doc for doc in candidates if doc in available_files]


# ── 基建任务注入 ──────────────────────────────────────────────

_SCAFFOLDING_TASK_BACKEND_CORE = {
    "name": "[基建] 后端核心骨架",
    "role_key": "backend_senior",
    "depends_on": [],
    "design_refs": ["docs/design/tech-stack.md", "docs/design/architecture.md"],
    "target_files": ["main.py", "requirements.txt", "app/config.py", "app/__init__.py", ".env.example", ".gitignore", "ruff.toml"],
    "description": (
        "搭建后端项目核心骨架文件。"
        "先用 Read 阅读 docs/design/tech-stack.md 和 docs/design/architecture.md。"
        "创建：项目入口文件（main.py/app.py）、依赖配置（requirements.txt/pyproject.toml）、"
        "应用工厂/配置模块（config.py，读取环境变量）、健康检查端点。"
        "同时创建：.env.example（列出所有需要的环境变量及示例值）、"
        ".gitignore（Python 标准：__pycache__、.venv、*.pyc、.env、.pytest_cache 等）、"
        "ruff.toml（Python 代码检查配置：line-length=120，select 常用规则）。"
        "只创建这些核心文件，不实现业务逻辑。"
    ),
    "_is_scaffolding": True,
}

_SCAFFOLDING_TASK_BACKEND_DB = {
    "name": "[基建] 数据库模型与连接",
    "role_key": "backend_senior",
    "depends_on": ["[基建] 后端核心骨架"],
    "design_refs": ["docs/design/tech-stack.md", "docs/design/database.md"],
    "target_files": ["app/database.py", "app/models/__init__.py", "app/models/base.py"],
    "description": (
        "搭建数据库基础设施。"
        "先用 Read 阅读 docs/design/database.md 获取所有表结构设计。"
        "创建：数据库连接模块（database.py/db.py，含连接池和 session 管理）、"
        "ORM 基类（Base Model，含 id/created_at/updated_at 通用字段）、"
        "根据设计文档创建所有数据库模型类（SQLAlchemy Model）。"
        "必须为设计文档中的每张表都创建对应的 Model 类，字段名和类型严格匹配。"
    ),
    "_is_scaffolding": True,
}

_SCAFFOLDING_TASK_BACKEND_API = {
    "name": "[基建] API 路由框架与工具",
    "role_key": "backend_senior",
    "depends_on": ["[基建] 后端核心骨架"],
    "design_refs": ["docs/design/tech-stack.md", "docs/design/api-protocol.md"],
    "target_files": ["app/api/__init__.py", "app/schemas/__init__.py", "app/schemas/common.py", "app/utils/__init__.py"],
    "description": (
        "搭建 API 基础设施。"
        "先用 Read 阅读 docs/design/api-protocol.md 获取接口规范。"
        "创建：路由注册入口（api/__init__.py，含 router 挂载）、"
        "统一响应格式（schemas/common.py，含成功/错误响应模型）、"
        "通用工具（utils/，如分页、重试、限流等）。"
        "只创建框架不实现具体 API 路由。"
    ),
    "_is_scaffolding": True,
}

_SCAFFOLDING_TASK_DEPLOY = {
    "name": "[基建] 第三方服务启动脚本",
    "role_key": "backend_senior",
    "depends_on": ["[基建] 后端核心骨架", "[基建] 数据库模型与连接"],
    "design_refs": ["docs/design/tech-stack.md", "docs/design/database.md"],
    "target_files": ["docker-compose.yml", "scripts/start_services.sh"],
    "description": (
        "创建第三方服务（PostgreSQL、Redis）的 docker-compose 配置和启动脚本。"
        "先用 Read 阅读 docs/design/tech-stack.md 和 docs/design/database.md 获取技术栈信息。"
        "创建：\n"
        "1. docker-compose.yml — 只包含 PostgreSQL 和 Redis 服务，配置端口映射、环境变量、数据卷持久化。\n"
        "2. scripts/start_services.sh — 启动脚本，逻辑为：\n"
        "   - 先检测 PostgreSQL 和 Redis 是否已运行（检查端口 5432/6379 是否可达）\n"
        "   - 如果已运行且可连接，直接跳过，打印\"使用已有服务\"\n"
        "   - 如果不可连接，执行 docker-compose up -d 创建并启动\n"
        "   - 启动后等待健康检查通过\n"
        "不需要创建 Dockerfile、不需要 Alembic 配置、不需要 Nginx/SSL 配置。"
    ),
    "_is_scaffolding": True,
}

_SCAFFOLDING_TASK_DEV_SCRIPTS = {
    "name": "[基建] 开发环境启动/停止脚本",
    "role_key": "backend_senior",
    "depends_on": ["[基建] 后端核心骨架", "[基建] 前端核心骨架"],
    "design_refs": ["docs/design/tech-stack.md"],
    "target_files": [
        "scripts/dev.sh",
        "scripts/start.sh",
        "scripts/stop.sh",
    ],
    "description": (
        "创建前后端开发环境的一键启动和停止脚本（非 Docker 方式，直接运行进程）。"
        "先用 Read 阅读 docs/design/tech-stack.md 获取前后端技术栈信息。\n"
        "创建以下脚本：\n"
        "1. scripts/start.sh — 一键启动前后端：\n"
        "   - 检查 Python 虚拟环境（.venv 或 venv），不存在则提示创建\n"
        "   - 检查 node_modules，不存在则自动 npm install\n"
        "   - 后台启动后端（uvicorn app.main:app --reload --host 0.0.0.0 --port 8000），"
        "日志输出到 logs/backend.log，PID 写入 .backend.pid\n"
        "   - 后台启动前端（npm run dev），日志输出到 logs/frontend.log，PID 写入 .frontend.pid\n"
        "   - 等待后端就绪（轮询 /health 或 /api/health 端口，最多 30 秒）\n"
        "   - 打印访问地址：http://localhost:8000（后端）、http://localhost:5173（前端）\n"
        "2. scripts/stop.sh — 一键停止前后端：\n"
        "   - 读取 .backend.pid 和 .frontend.pid，发送 SIGTERM\n"
        "   - 如果进程未退出，3 秒后 SIGKILL\n"
        "   - 删除 PID 文件\n"
        "3. scripts/dev.sh — 开发模式（前台运行，Ctrl+C 同时停止两者）：\n"
        "   - 启动后端和前端（类似 start.sh），但用 trap 捕获 SIGINT/SIGTERM\n"
        "   - 收到信号时同时 kill 两个子进程\n"
        "   - 适合日常开发使用\n"
        "脚本要求：\n"
        "- 使用 bash，头部加 #!/usr/bin/env bash + set -euo pipefail\n"
        "- 自动检测操作系统（Linux/macOS），Windows 用户通过 Git Bash 或 WSL 使用\n"
        "- 端口冲突时给出明确提示\n"
        "- 使用函数封装，避免重复代码\n"
        "注意：此脚本与 docker-compose 方式互补，开发者可以选择任一方式启动。"
    ),
    "_is_scaffolding": True,
}

_SCAFFOLDING_TASK_SECURITY = {
    "name": "[基建] 安全基础设施与中间件",
    "role_key": "backend_senior",
    "depends_on": ["[基建] 后端核心骨架", "[基建] API 路由框架与工具"],
    "design_refs": ["docs/design/tech-stack.md", "docs/design/architecture.md", "docs/design/api-list.md"],
    "target_files": ["app/security/__init__.py", "app/security/auth.py", "app/security/dependencies.py", ".env.example"],
    "description": (
        "创建安全基础设施。"
        "先用 Read 阅读 docs/design/tech-stack.md 和 docs/design/api-list.md。"
        "创建：security/ 目录，包含认证模块（auth.py，API Key 或 JWT 认证，支持可选认证——PRD 未要求时默认跳过）、"
        "依赖注入（dependencies.py，get_current_user 等 FastAPI Depends 工具）、"
        "CORS 配置（在 FastAPI app 初始化中配置，仅允许配置的 origin，不要用 '*'）、"
        "输入校验（确保所有 API 路由参数使用 Pydantic model 验证，不直接使用 dict）、"
        "密钥管理（.env.example 列出所有需要的环境变量，不包含真实密钥值，必须包含 VITE_API_KEY 供前端使用）。"
        "日志和 API 响应中 API Key 必须脱敏显示为 sk-***...***。\n"
        "【关键】config.py 中的 Settings(BaseSettings) 必须设置 extra='ignore'，"
        "否则前端 VITE_* 环境变量会导致后端启动崩溃（pydantic 默认拒绝未知字段）。"
        "CORS_ORIGINS 必须包含 http://localhost:5173（前端默认 dev 端口）。"
    ),
    "_is_scaffolding": True,
}

_SCAFFOLDING_TASK_TEST_INFRA = {
    "name": "[基建] 测试基础设施与配置",
    "role_key": "backend_dev",
    "depends_on": ["[基建] 后端核心骨架"],
    "design_refs": ["docs/design/tech-stack.md", "docs/design/api-list.md"],
    "target_files": ["tests/__init__.py", "tests/conftest.py", "pyproject.toml"],
    "description": (
        "配置测试基础设施。"
        "先用 Read 阅读 docs/design/tech-stack.md。"
        "创建：tests/ 目录结构、conftest.py（内存 SQLite fixture 用于测试、测试客户端 fixture、"
        "异步事件循环 fixture）、pyproject.toml 中添加 pytest 配置（[tool.pytest.ini_options] 配置 asyncio_mode、"
        "testpaths、--cov 默认参数，[tool.coverage.run]/[tool.coverage.report] 配置最低 80% 覆盖率门禁）。"
        "确保 pytest + pytest-asyncio + httpx 作为 dev 依赖可用。"
    ),
    "_is_scaffolding": True,
}

_SCAFFOLDING_TASK_FRONTEND_CORE = {
    "name": "[基建] 前端核心骨架",
    "role_key": "frontend_senior",
    "depends_on": [],
    "design_refs": ["docs/design/tech-stack.md", "docs/design/architecture.md"],
    "target_files": ["package.json", "vite.config.ts", "src/main.ts", "src/App.vue", "src/types/index.ts", "eslint.config.js", ".gitignore"],
    "description": (
        "搭建前端项目核心骨架文件。"
        "先用 Read 阅读 docs/design/tech-stack.md 和 docs/design/architecture.md。"
        "创建：package.json（含依赖声明）、构建配置（vite.config.ts/webpack.config.js）、"
        "入口文件（main.ts/main.tsx）、根组件（App.vue/App.tsx）、"
        "全局类型定义（types/）。"
        "同时创建：eslint.config.js（ESLint 配置，含 Vue/React 插件规则）、"
        "前端 .gitignore（node_modules、dist、.env 等）。"
        "只创建这些核心文件，不实现具体页面。"
    ),
    "_is_scaffolding": True,
}

_SCAFFOLDING_TASK_FRONTEND_ROUTING = {
    "name": "[基建] 前端路由与状态管理",
    "role_key": "frontend_senior",
    "depends_on": ["[基建] 前端核心骨架"],
    "design_refs": ["docs/design/tech-stack.md", "docs/design/architecture.md", "docs/design/api-protocol.md"],
    "target_files": ["src/router/index.ts", "src/api/request.ts", "src/stores/index.ts"],
    "description": (
        "搭建前端路由和状态管理基础设施。"
        "先用 Read 阅读 docs/design/architecture.md 获取页面结构。"
        "创建：路由配置文件（router/，含所有页面路由定义，页面组件用占位符）、"
        "API 请求封装（api/request.ts，含 axios 实例、拦截器、错误处理）、"
        "全局状态 Store（stores/，如使用 Pinia/Zustand）。"
        "只创建框架，页面组件用占位符，不实现具体业务逻辑。"
    ),
    "_is_scaffolding": True,
}

_FRONTEND_KEYWORDS = [
    "前端框架", "vue", "react", "angular", "svelte", "solid",
    "element", "ant design", "material", "tailwind", "bootstrap",
    "vite", "webpack", "next.js", "nuxt", "gatsby", "remix",
    "pinia", "vuex", "redux", "mobx", "zustand", "recoil",
    "前端页面", "用户界面", "ui 框架", "component",
    "spa", "ssr", "前端技术", "frontend", "前端开发",
    "typescript", "javascript", "css", "scss", "less",
]


def _has_frontend_requirements(design_content: str, tasks: list[dict]) -> bool:
    """检测项目是否需要前端开发。"""
    if not design_content and not tasks:
        return False
    if design_content:
        lower = design_content.lower()
        for kw in _FRONTEND_KEYWORDS:
            if kw in lower:
                return True
    for task in tasks:
        if task.get("role_key") == "frontend_dev":
            return True
    return False


def _inject_scaffolding_tasks(
    tasks: list[dict],
    design_content: str,
    design_sections: list[dict],
    workdir: str = "",
) -> list[dict]:
    """在 LLM 拆解的任务列表前插入基建任务，并将所有业务任务依赖基建任务。

    根据 docs/design/tech-stack.md 动态选择 scaffolding 模板。
    解析失败时 fallback 到 Python 默认模板。
    """
    if not tasks:
        return tasks

    # 解析技术栈，获取动态 scaffolding 模板
    scaffolding_map = None
    if workdir:
        from app.core.tech_stack import parse_tech_stack_from_file, get_scaffolding_templates
        ts_path = os.path.join(workdir, "docs", "design", "tech-stack.md")
        ts = parse_tech_stack_from_file(ts_path)
        if ts:
            scaffolding_map = get_scaffolding_templates(ts)
            logger.info(f"[DECOMPOSER] 动态技术栈脚手架: lang={ts.backend_language}, fw={ts.backend_framework}")

    # Fallback：使用原有 Python 硬编码模板
    if not scaffolding_map:
        scaffolding_map = {
            "backend_core": _SCAFFOLDING_TASK_BACKEND_CORE,
            "backend_db": _SCAFFOLDING_TASK_BACKEND_DB,
            "backend_api": _SCAFFOLDING_TASK_BACKEND_API,
            "deploy": _SCAFFOLDING_TASK_DEPLOY,
            "dev_scripts": _SCAFFOLDING_TASK_DEV_SCRIPTS,
            "security": _SCAFFOLDING_TASK_SECURITY,
            "test_infra": _SCAFFOLDING_TASK_TEST_INFRA,
            "frontend_core": _SCAFFOLDING_TASK_FRONTEND_CORE,
            "frontend_routing": _SCAFFOLDING_TASK_FRONTEND_ROUTING,
        }

    scaffolding_tasks = []
    existing_names = {t.get("name") for t in tasks}

    # 后端基建
    has_backend = any(t.get("role_key") in ("backend_dev", "architect") for t in tasks)
    backend_scaffolds = []
    if has_backend:
        for key in ("backend_core", "backend_db", "backend_api", "deploy", "security", "test_infra"):
            tmpl = scaffolding_map.get(key)
            if tmpl and tmpl["name"] not in existing_names:
                scaffolding_tasks.append(dict(tmpl))
                backend_scaffolds.append(tmpl)

    # 前端基建
    has_frontend = _has_frontend_requirements(design_content, tasks)
    frontend_scaffolds = []
    if has_frontend:
        for key in ("frontend_core", "frontend_routing"):
            tmpl = scaffolding_map.get(key)
            if tmpl and tmpl["name"] not in existing_names:
                scaffolding_tasks.append(dict(tmpl))
                frontend_scaffolds.append(tmpl)

    # 开发脚本：前后端都存在时注入
    if has_backend and has_frontend:
        dev_tmpl = scaffolding_map.get("dev_scripts")
        if dev_tmpl and dev_tmpl["name"] not in existing_names:
            scaffolding_tasks.append(dict(dev_tmpl))

    if not scaffolding_tasks:
        return tasks

    # 后端业务任务依赖 DB 基建、API 基建和安全基建
    backend_db_name = scaffolding_map["backend_db"]["name"]
    backend_api_name = scaffolding_map["backend_api"]["name"]
    backend_security_name = scaffolding_map["security"]["name"]
    # 前端业务任务依赖前端路由基建
    frontend_routing_name = scaffolding_map["frontend_routing"]["name"]

    for task in tasks:
        existing_deps = set(task.get("depends_on", []))
        role = task.get("role_key", "")
        if role == "backend_dev":
            needed = {backend_db_name, backend_api_name, backend_security_name} & {s["name"] for s in backend_scaffolds}
            if needed - existing_deps:
                task["depends_on"] = list(existing_deps | needed)
        if role == "frontend_dev" and has_frontend:
            if frontend_routing_name not in existing_deps and frontend_routing_name in {s["name"] for s in frontend_scaffolds}:
                task["depends_on"] = list(existing_deps | {frontend_routing_name})

    scaffolding_names = [t["name"] for t in scaffolding_tasks]
    logger.info(f"[DECOMPOSER] 注入 {len(scaffolding_tasks)} 个基建任务: {scaffolding_names}")
    tasks = scaffolding_tasks + tasks
    return tasks


# ── 语义去重：移除与基建任务重叠的 LLM 任务 ─────────────────────

# 基建任务的语义指纹：关键词 → 对应基建任务名
_SCAFFOLDING_FINGERPRINTS = {
    "backend_core": {
        "name": "[基建] 后端核心骨架",
        "keywords": ["后端核心骨架", "后端项目骨架", "后端骨架搭建", "后端项目搭建",
                       "backend.*骨架", "backend.*scaffold", "项目骨架.*后端",
                       "后端基础架构", "后端初始化", "fastapi.*初始化", "flask.*初始化"],
    },
    "backend_db": {
        "name": "[基建] 数据库模型与连接",
        "keywords": ["数据库模型", "数据库基类", "数据库连接", "database.*model",
                       "orm.*模型", "sqlalchemy.*model", "数据模型.*定义",
                       "base.*model", "模型基类"],
    },
    "backend_api": {
        "name": "[基建] API 路由框架与工具",
        "keywords": ["api.*路由.*框架", "路由框架.*工具", "api.*基础设施",
                       "路由.*基础", "api.*scaffold", "router.*框架",
                       "接口框架搭建"],
    },
    "frontend_core": {
        "name": "[基建] 前端核心骨架",
        "keywords": ["前端核心骨架", "前端项目骨架", "前端骨架搭建", "前端项目搭建",
                       "frontend.*骨架", "frontend.*scaffold", "项目骨架.*前端",
                       "前端基础架构", "前端初始化", "vue.*初始化", "react.*初始化"],
    },
    "frontend_routing": {
        "name": "[基建] 前端路由与状态管理",
        "keywords": ["前端路由.*状态管理", "router.*store", "路由.*pinia",
                       "路由.*vuex", "路由.*状态", "状态管理.*路由",
                       "前端.*路由.*配置", "前端路由搭建"],
    },
    "deploy": {
        "name": "[基建] 第三方服务启动脚本",
        "keywords": ["docker.*compose", "部署.*配置", "第三方.*服务",
                       "数据库.*启动", "redis.*启动", "启动脚本"],
    },
}


def _deduplicate_llm_scaffolding_overlap(tasks: list[dict]) -> list[dict]:
    """移除 LLM 生成的与基建任务语义重叠的任务。

    检查每个 backend_senior/frontend_senior 角色的 LLM 任务，
    如果其名称或描述与某个基建任务的关键词匹配，则移除该 LLM 任务。
    """
    if not tasks:
        return tasks

    removed = []
    deduped = []
    for task in tasks:
        role = task.get("role_key", "")
        # 只检查高级角色（通常基建类任务用 senior 角色）
        if role not in ("backend_senior", "frontend_senior", "architect"):
            deduped.append(task)
            continue

        task_text = f"{task.get('name', '')} {task.get('description', '')}".lower()
        is_overlap = False

        for fp_key, fp_info in _SCAFFOLDING_FINGERPRINTS.items():
            for kw_pattern in fp_info["keywords"]:
                try:
                    if re.search(kw_pattern, task_text):
                        logger.info(
                            f"[DECOMPOSER] 语义去重: 移除 LLM 任务「{task['name']}」"
                            f"（与基建任务「{fp_info['name']}」重叠，匹配关键词: {kw_pattern}）"
                        )
                        removed.append(task["name"])
                        is_overlap = True
                        break
                except re.error:
                    pass
            if is_overlap:
                break

        if not is_overlap:
            deduped.append(task)

    if removed:
        logger.info(f"[DECOMPOSER] 语义去重移除了 {len(removed)} 个与基建重叠的 LLM 任务: {removed}")

    return deduped


# ── 运维文档任务注入 ──────────────────────────────────────────

_DOCS_TASK = {
    "name": "[运维] 工程化基建与项目文档",
    "role_key": "devops_writer",
    "depends_on": [],
    "design_refs": ["docs/design/tech-stack.md", "docs/design/architecture.md", "docs/design/deployment.md"],
    "target_files": ["README.md", "INSTALL.md", "RUN.md", "DEPLOY.md", "Makefile", ".pre-commit-config.yaml", ".env.example", ".github/workflows/ci.yml"],
    "description": (
        "在所有开发任务完成后，完成工程化基建和运维文档。"
        "用 Read 阅读项目的依赖配置文件、入口文件等关键文件提取真实配置。\n"
        "第一部分 — 工程化基建（创建以下文件到项目根目录）：\n"
        "1. Makefile：包含标准 target（dev: 启动服务、test: pytest --cov、lint: ruff check + format、"
        "docker-build: Docker 镜像构建、migrate: alembic upgrade head）\n"
        "2. .pre-commit-config.yaml：配置 ruff + ruff-format 钩子\n"
        "3. .env.example：列出所有环境变量及说明，确保无真实密钥\n"
        "4. .github/workflows/ci.yml：CI 流水线（lint → test → coverage check → build），PR 触发\n"
        "5. 检查项目中是否使用了 structlog（结构化 JSON 日志），如果仍使用 logging.getLogger 则替换\n"
        "第二部分 — 运维文档：\n"
        "1. README.md — 项目简介、技术栈、功能列表、快速开始（make dev）\n"
        "2. INSTALL.md — 环境要求、依赖安装、环境变量配置、数据库初始化（make migrate）\n"
        "3. RUN.md — 后端/前端启动命令（从实际配置文件提取）、API 地址、常见问题排查\n"
        "4. DEPLOY.md — 服务器要求、部署步骤\n"
        "关键：所有命令必须基于实际项目文件，可直接复制执行。"
    ),
    "_is_docs": True,
}


def _inject_docs_task(tasks: list[dict]) -> list[dict]:
    """在任务列表末尾注入运维文档任务，依赖所有非基建非文档任务。"""
    if not tasks:
        return tasks

    # 检查是否已有 devops_writer 任务或同名任务（避免重复）
    if any(t.get("role_key") == "devops_writer" for t in tasks):
        return tasks
    if any(t.get("name") == _DOCS_TASK["name"] for t in tasks):
        return tasks

    # 文档任务只依赖非基建/非文档/非测试的开发任务
    # 测试任务和 code_reviewer 任务经常失败，不应阻塞文档生成
    dev_task_names = [
        t["name"] for t in tasks
        if not t.get("_is_scaffolding") and not t.get("_is_docs") and not t.get("_is_test")
        and t.get("role_key", "") not in ("code_reviewer", "test_writer", "integration_tester")
    ]

    docs_task = dict(_DOCS_TASK)
    docs_task["depends_on"] = dev_task_names

    logger.info(f"[DECOMPOSER] 注入运维文档任务，依赖 {len(dev_task_names)} 个开发任务")
    return tasks + [docs_task]


# ── 集成测试任务注入 ──────────────────────────────────────────

_INTEGRATION_TEST_TASK = {
    "name": "[集成测试] 系统全流程验证",
    "role_key": "integration_tester",
    "design_refs": [
        "docs/design/api-list.md", "docs/design/api-protocol.md",
        "docs/design/contract.md", "docs/design/state-machine.md",
        "docs/design/architecture.md", "docs/design/database.md",
        "docs/design/tech-stack.md",
    ],
    "target_files": [],
    "_is_test": True,
    "_is_integration_test": True,
}


def _inject_integration_test_task(tasks: list[dict]) -> list[dict]:
    """在所有开发任务完成后注入单个集成测试任务。"""
    if not tasks:
        return tasks

    # 跳过已存在（幂等）
    if any(t.get("role_key") == "integration_tester" for t in tasks):
        return tasks

    # 收集所有 dev 任务名（排除基建/文档/测试/code_reviewer）
    dev_task_names = [
        t["name"] for t in tasks
        if not t.get("_is_scaffolding") and not t.get("_is_docs") and not t.get("_is_test")
        and t.get("role_key", "") not in ("code_reviewer", "test_writer", "integration_tester")
    ]

    if not dev_task_names:
        return tasks

    integration_task = dict(_INTEGRATION_TEST_TASK)
    integration_task["depends_on"] = dev_task_names
    integration_task["description"] = (
        f"在所有 {len(dev_task_names)} 个开发任务完成后，执行系统集成测试。\n\n"
        f"【测试步骤】\n"
        f"1. 阅读设计文档（docs/design/ 目录下所有文档），理解系统功能和 API\n"
        f"2. 阅读项目根目录的 README.md 或 RUN.md 了解启动方式\n"
        f"   - 如果没有启动文档，从 package.json（scripts 段）和 pyproject.toml 推断启动命令\n"
        f"3. 安装项目依赖（pip install -r requirements.txt / npm install）\n"
        f"4. 启动后端服务，确认 /health 或 /docs 可访问\n"
        f"5. 启动前端服务，确认页面可正常加载\n"
        f"6. 使用 curl 逐个测试后端 API（参考 docs/design/api-list.md）\n"
        f"   - 正常请求（正确参数）\n"
        f"   - 边界条件（空值、极值、非法类型）\n"
        f"   - 错误场景（404、权限不足、重复提交）\n"
        f"7. 使用浏览器进行前端页面测试：\n"
        f"   - 导航到前端页面，测试核心用户流程\n"
        f"   - 验证页面渲染、表单提交、列表展示、错误提示\n"
        f"   - 检查 UI 交互是否正常（按钮、链接、弹窗等）\n"
        f"8. 输出结构化测试报告\n\n"
        f"【测试报告格式】\n"
        f"集成测试报告\n"
        f"=============\n"
        f"测试时间: YYYY-MM-DD HH:MM\n"
        f"测试环境: 后端 http://localhost:PORT, 前端 http://localhost:PORT\n\n"
        f"通过的功能:\n"
        f"- [x] 功能A: 描述\n\n"
        f"发现的 Bug:\n"
        f"- BUG-1: 描述 | 严重程度: high/medium/low | 重现步骤: ... | 预期: ... | 实际: ...\n\n"
        f"总结: 通过 X / 失败 Y / 总计 Z\n\n"
        f"【严格约束】\n"
        f"- 不要创建或修改业务代码文件\n"
        f"- 如果发现 bug，在测试报告中详细记录，不要尝试修复\n"
        f"- 测试必须实际启动服务并执行操作，不要模拟测试结果\n"
        f"- 后端/前端启动失败时，先排查原因（检查依赖、配置、端口），确保能启动\n"
        f"- 如果端口被占用，先 kill 进程再启动，或使用备用端口\n"
    )

    logger.info(f"[DECOMPOSER] 注入集成测试任务，依赖 {len(dev_task_names)} 个开发任务")
    return tasks + [integration_task]


# ── 前端页面集成任务注入 ──────────────────────────────────────────

_FRONTEND_INTEGRATION_TASK = {
    "name": "[集成] 前端页面组装",
    "role_key": "frontend_senior",
    "depends_on": [],
    "design_refs": ["docs/design/architecture.md", "docs/design/api-protocol.md"],
    "target_files": [],
    "description": "",
    "_is_scaffolding": False,
}


def _inject_frontend_integration_task(tasks: list[dict]) -> list[dict]:
    """在所有前端业务任务完成后注入页面集成任务。

    根因：scaffolding 创建占位 HomePage，frontend_dev 任务各自创建独立组件，
    但没有任何任务将这些组件组装到主页面中。此任务负责读取所有已创建的组件，
    并将它们正确地集成到页面组件中。
    """
    frontend_dev_tasks = [
        t for t in tasks
        if t.get("role_key") == "frontend_dev"
    ]
    if not frontend_dev_tasks:
        return tasks

    frontend_dev_names = [t["name"] for t in frontend_dev_tasks]
    frontend_routing_tasks = [
        t for t in tasks
        if t.get("role_key") == "frontend_senior" and "路由" in t.get("name", "")
    ]
    frontend_routing_names = [t["name"] for t in frontend_routing_tasks]

    depends_on = list(set(frontend_dev_names + frontend_routing_names))

    target_files_set: set[str] = set()
    for t in frontend_routing_tasks:
        target_files_set.update(t.get("target_files", []))
    # 识别页面文件（pages/ 或 views/ 目录下的 .vue/.tsx 文件）
    for t in frontend_dev_tasks:
        for f in t.get("target_files", []):
            if "/pages/" in f or "/views/" in f:
                target_files_set.add(f)
    target_files = sorted(target_files_set)

    integration_task = dict(_FRONTEND_INTEGRATION_TASK)
    integration_task["depends_on"] = depends_on
    integration_task["target_files"] = target_files if target_files else ["src/pages/HomePage.vue", "src/views/HomePage.vue"]
    integration_task["description"] = (
        "将所有前端组件集成到主页面中，完成页面组装。\n\n"
        "【背景】\n"
        "项目基建任务已创建了路由和页面占位组件，前端业务任务已创建了各个功能组件。\n"
        f"本任务需要将这些组件正确地组装到页面文件中，使前端成为一个可用的完整应用。\n\n"
        "【执行步骤】\n"
        "1. 用 Glob 扫描 src/components/ 和 src/composables/ 目录，列出所有已创建的组件和 composable\n"
        "2. 用 Read 阅读每个组件文件，理解其 props、emits、slots 和功能\n"
        "3. 用 Read 阅读 src/stores/ 目录下的状态管理文件，理解数据流\n"
        "4. 用 Read 阅读 src/api/ 目录下的 API 封装文件，理解接口调用方式\n"
        "5. 用 Read 阅读 docs/design/architecture.md 的前端架构部分，理解预期的页面布局和组件关系\n"
        "6. 用 Read 阅读当前的页面组件文件（pages/ 或 views/ 目录），理解占位结构\n"
        "7. 用 Edit 或 Write 重写页面组件，将所有功能组件正确导入并组装\n\n"
        "【组装要求】\n"
        "- 每个组件必须正确导入（import）并注册使用，不能有未使用的导入\n"
        "- 组件间的数据流必须通过 props/emits 或 Pinia store 连接\n"
        "- 页面布局必须符合 architecture.md 中描述的结构\n"
        "- 必须处理加载状态、空状态、错误状态\n"
        "- 响应式布局：移动端和桌面端都要可用\n"
        "- 所有交互必须实际可用（输入、选择、点击、复制等）\n\n"
        "【验收标准】\n"
        "- npm run build 成功（无 TypeScript 错误）\n"
        "- 页面加载后所有组件正确渲染\n"
        "- 用户可以完成核心交互流程（输入 → 选择 → 转换 → 查看结果）\n"
    )

    logger.info(f"[DECOMPOSER] 注入前端页面集成任务，依赖 {len(depends_on)} 个前端任务")
    return tasks + [integration_task]


# ── 契约文件生成 ──────────────────────────────────────────────


def _generate_contract_file(design_content: str, workdir: str) -> str:
    """从设计文档中提取数据契约，生成 docs/design/contract.md。"""
    contract_parts = [
        "# 数据契约文件\n\n"
        "> 本文件由系统自动生成，定义了项目中所有关键数据结构的字段名。\n"
        "> **所有开发、测试任务必须严格遵守本文件中的字段名定义。**\n"
        "> 禁止自行发明字段名，模型字段、API 响应字段、测试断言字段必须与契约一致。\n"
    ]

    # 提取数据库设计章节（兼容带编号标题如 "## 4. 数据库设计"）
    db_sections = re.findall(
        r'(##\s+[\d.]*\s*[^#]*数据库[^\n]*\n.*?)(?=\n##\s+[\d.]*\s*[^#]|\Z)', design_content, re.DOTALL
    )
    if db_sections:
        contract_parts.append("\n## 数据库模型字段\n")
        contract_parts.extend(db_sections)

    # 提取 API 接口相关章节（兼容带编号标题如 "## 5. API 接口清单"）
    api_sections = re.findall(
        r'(##\s+[\d.]*\s*[^#]*(?:API|接口协议|接口清单)[^\n]*\n.*?)(?=\n##\s+[\d.]*\s*[^#]|\Z)',
        design_content, re.DOTALL,
    )
    if api_sections:
        contract_parts.append("\n## API 接口定义\n")
        contract_parts.extend(api_sections)

    content = "\n".join(contract_parts)

    design_dir = os.path.join(workdir, "docs", "design")
    os.makedirs(design_dir, exist_ok=True)
    path = os.path.join(design_dir, "contract.md")

    with open(path, "w", encoding="utf-8") as f:
        f.write(content)

    logger.info(f"[DECOMPOSER] 契约文件已生成: docs/design/contract.md ({len(content)} 字符)")
    return content


def _derive_role_requirements(tasks: list[dict]) -> list[dict]:
    """从任务列表中推导角色需求清单。"""
    from collections import defaultdict

    role_task_counts = defaultdict(int)
    role_tasks = defaultdict(list)
    for task in tasks:
        if task.get("_is_scaffolding") or task.get("_is_docs"):
            continue
        role = task.get("role_key", "")
        if not role:
            continue
        role_task_counts[role] += 1
        role_tasks[role].append(task["name"])

    if not role_task_counts:
        return []

    # 构建依赖图
    dep_graph = {t["name"]: set(t.get("depends_on", [])) for t in tasks}

    requirements = []
    for role, count in role_task_counts.items():
        task_names_for_role = role_tasks[role]
        if count <= 1:
            min_instances = 1
        else:
            has_internal_dep = False
            for tname in task_names_for_role:
                for dep in dep_graph.get(tname, set()):
                    if dep in task_names_for_role:
                        has_internal_dep = True
                        break
                if has_internal_dep:
                    break

            if has_internal_dep:
                min_instances = min(max(count - 1, 1), 3)
            else:
                min_instances = min(count, 3)

        requirements.append({
            "role_key": role,
            "min_instances": min_instances,
            "reason": f"共 {count} 个任务需要 {role} 角色执行",
        })

    logger.info(f"[DECOMPOSER] 角色需求: {requirements}")
    return requirements


# ── 设计文档拆分 ──────────────────────────────────────────────

def _split_design_doc(content: str, workdir: str) -> list[dict]:
    """将 DESIGN.md 按 ## 标题拆分为独立文件，保存到 docs/design/ 目录。"""
    parts = re.split(r'\n(?=## )', content)

    real_parts = []
    for part in parts:
        part = part.strip()
        if not part or part.startswith("# ") and not part.startswith("## "):
            continue
        if part.startswith("## "):
            real_parts.append(part)

    design_dir = os.path.join(workdir, "docs", "design")
    os.makedirs(design_dir, exist_ok=True)

    saved = []
    used_names = set()

    for i, part in enumerate(real_parts):
        first_line = part.split("\n")[0]
        title_text = re.sub(r'^##\s+\d*\.?\s*', '', first_line).strip()

        filename = None
        slug = None
        for key, fname in _SECTION_FILE_MAP.items():
            if key in title_text:
                filename = fname
                slug = fname.replace(".md", "")
                break

        if filename is None:
            idx = 0
            while idx < len(_DEFAULT_SECTION_NAMES):
                candidate = _DEFAULT_SECTION_NAMES[idx]
                if candidate not in used_names:
                    filename = candidate
                    slug = candidate.replace(".md", "")
                    break
                idx += 1
            if filename is None:
                filename = f"section-{i:02d}.md"
                slug = f"section-{i:02d}"

        used_names.add(filename)
        rel_path = f"docs/design/{filename}"
        abs_path = os.path.join(workdir, rel_path)

        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(part + "\n")

        saved.append({"file": rel_path, "title": title_text, "slug": slug})

    logger.info(f"[DECOMPOSER] 设计文档拆分: {len(saved)} 个文件 → docs/design/")
    return saved


# ── 主节点 ──────────────────────────────────────────────────────


async def decomposer_node(state: CompanyState) -> CompanyState:
    """使用 Claude Code：单次调用同时生成系统设计文档 + 拆解为具体开发任务"""
    workdir = state.get("workdir", "")
    requirement = state["requirement"]
    report = state.get("analysis_report", "")
    prd = state.get("product_doc", "")

    logger.info(f"[DECOMPOSER] 开始拆解 (workdir={workdir})")

    # ============================================================
    # 两步调用：先设计文档，再任务拆解
    # 拆成两步避免单次输出量过大导致超时
    # ============================================================

    # 将 PRD 和分析报告写入文件，让 Claude Code 用 Read 工具读取
    docs_dir = os.path.join(workdir, "docs") if workdir else "docs"
    os.makedirs(docs_dir, exist_ok=True)

    prd_path = os.path.join(docs_dir, "PRD.md")
    with open(prd_path, "w", encoding="utf-8") as f:
        f.write(prd or "(无 PRD 内容)")
    logger.info(f"[DECOMPOSER] PRD 已写入: {prd_path} ({len(prd or '')} 字符)")

    report_path = os.path.join(docs_dir, "analysis_report.md")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(report or "(无分析报告内容)")
    logger.info(f"[DECOMPOSER] 分析报告已写入: {report_path} ({len(report or '')} 字符)")

    # ── 第一步：生成系统设计文档 ──
    logger.info("[DECOMPOSER] 第一步: 生成系统设计文档...")

    # 从 PRD 和需求文本中提取技术栈信号，注入为强约束
    prd_tech_constraint = ""
    try:
        from app.core.tech_stack import extract_tech_stack_signals, build_prd_tech_constraint
        combined_text = (prd or "") + "\n" + (requirement or "")
        tech_signals = extract_tech_stack_signals(combined_text)
        if tech_signals:
            prd_tech_constraint = build_prd_tech_constraint(tech_signals)
            logger.info(f"[DECOMPOSER] PRD 技术栈信号: {tech_signals}")
    except Exception as e:
        logger.debug(f"[DECOMPOSER] PRD 技术栈信号提取跳过: {e}")

    design_prompt = f"""请为这个项目生成完整的系统设计文档。

第一步：用 Read 工具读取以下两个文件（各读一次即可，不要分页反复读取）：
- docs/PRD.md — 产品需求文档
- docs/analysis_report.md — 需求分析报告

第二步：阅读完毕后，直接输出完整的系统设计文档（Markdown），不要做任何其他操作。

{prd_tech_constraint}
<rules>
- **严格遵守用户指定的技术栈**：如果用户指定了 Python+FastAPI，就绝不能使用 Java/Spring Boot；如果指定了 PostgreSQL，就绝不能使用 MySQL。以用户需求中的技术栈为准。PRD 中明确提到的所有框架、库、工具必须在设计文档中使用完全相同的版本和名称，不得替换
- **不要添加用户未提及的模块**：如果用户说"不需要用户系统"，就绝不能设计用户注册/登录/权限模块；如果用户说"自用工具"，就绝不能设计多用户/多租户架构
- **数据库只设计需求中明确提到的表**：不要从通用企业模板中搬入用户表、角色表、业务单据表等与需求无关的表
- **简洁原则**：这是一个具体的项目，不是通用平台，架构设计应尽量精简，只包含需求中明确要求的功能
- **每个文件只读一次**：PRD 和分析报告各用一次 Read 读取全部内容，不要分页读取
</rules>

输出完整的系统设计文档（Markdown），包含以下章节，每个章节都必须包含实质内容：
- 技术选型（后端/前端/数据库/缓存等，选型理由）
- 系统架构（模块划分和数据流向）
- 接口协议规范（RESTful、鉴权、响应格式、错误码）
- 数据库设计（表格形式：表名/字段名/类型/约束/说明）
- API 接口清单（方法/路径/说明/权限，含请求响应格式）
- 状态机定义（状态列表和合法流转路径）
- 扩展性设计（预留字段、版本管理、幂等性）
- 非功能性设计（安全、性能、日志监控）
- 安全设计：认证流程（API Key / JWT）、限流方案、密钥管理策略、输入校验策略、CORS 策略
- 测试策略：测试金字塔（单元 70% / 集成 20% / E2E 10%）、mock 策略、覆盖率目标（≥80%）

文档总长度不少于 3000 字，不要省略任何章节。直接输出 Markdown 内容，不要输出其他内容。"""

    design_result = await run_claude_task(
        design_prompt,
        workdir if workdir else ".",
        task_name="系统设计文档",
        max_turns=25,
        tools="Read,Glob,Grep",
        max_budget_usd=3.0,
        timeout=7200,
    )

    design_content = ""
    design_sections = []

    if design_result is None:
        logger.error("[DECOMPOSER] 第一步返回 None（Claude CLI 可能未正确启动），跳过设计文档")
    elif not design_result.get("is_error", False):
        design_content = design_result["result"].strip()
        logger.info(f"[DECOMPOSER] 第一步完成: 设计文档 {len(design_content)} 字符, 耗费 ${design_result.get('cost_usd', 0):.4f}")
    else:
        logger.error(f"[DECOMPOSER] 第一步失败: {design_result['result'][:200]}")

    # ── 第二步：基于设计文档拆解任务 ──
    # 如果第一步成功生成了设计文档，保存到文件供第二步读取
    tasks_json_text = ""

    if design_content and len(design_content) >= 100:
        # 保存并拆分设计文档
        design_path = os.path.join(workdir, "DESIGN.md") if workdir else "DESIGN.md"
        with open(design_path, "w", encoding="utf-8") as f:
            f.write(design_content)
        logger.info(f"[DECOMPOSER] DESIGN.md 已保存: {design_path}")

        design_sections = _split_design_doc(design_content, workdir)
        _generate_contract_file(design_content, workdir)

        # 生成结构化契约
        try:
            from app.core.contract.manifest import generate_manifest_from_design, save_manifest
            company_id = state.get("company_id", "")
            manifest = generate_manifest_from_design(design_content, project_id=str(company_id))
            manifest_path = save_manifest(manifest, workdir)
            logger.info(f"[DECOMPOSER] 结构化契约已生成: {manifest_path}")
        except Exception as e:
            logger.warning(f"[DECOMPOSER] 结构化契约生成失败（不影响主流程）: {e}")

        # 校验设计文档完整性
        required_sections = ["技术选型", "系统架构", "接口协议", "数据库设计", "API"]
        missing = [s for s in required_sections if s not in design_content]
        if missing:
            logger.warning(f"[DECOMPOSER] 设计文档缺少章节: {missing}")

        # 第二步：任务拆解
        logger.info("[DECOMPOSER] 第二步: 基于设计文档拆解任务...")

        task_prompt = """请基于已有的系统设计文档，将项目拆解为具体的开发子任务。

先用 Read 工具读取以下文件：
- docs/PRD.md — 产品需求文档
- DESIGN.md — 系统设计文档（已生成）
- docs/design/ 目录下的各设计文档章节
- docs/design/openapi.yaml — API 接口规范（如果存在，**最高优先级**）
- docs/design/test-plan.md — 测试计划（如果存在）

注意：产品经理的 PRD 是业务视角的描述。你需要从设计文档中提取技术实现方案：
- 从数据库设计推导 Model 类和字段定义
- 从 API 接口清单推导路由和 Schema 定义
- 从状态机定义推导业务逻辑
将这些技术方案嵌入到对应开发任务的 description 中。

<contract_rules>
**契约约束（最高优先级）**：如果 docs/design/openapi.yaml 存在，所有任务必须严格遵循：

1. **后端任务（backend_dev）**：
   - description 中必须列出该任务实现的 API 端点（路径必须与 openapi.yaml 完全一致）
   - description 中必须引用 openapi.yaml 中的 request/response schema 定义
   - **禁止自行发明 API 路径或字段名**，所有接口必须来自 openapi.yaml

2. **前端任务（frontend_dev）**：
   - description 中必须列出该任务调用的 API 端点
   - description 中必须说明预期的响应数据结构（用于 TypeScript 类型定义）
   - API 调用路径必须与 openapi.yaml 完全一致

3. **基建任务（backend_senior/frontend_senior）**：
   - 不直接受契约约束，但应确保基础设施支持契约中定义的接口

4. **测试约束**：如果 docs/design/test-plan.md 存在，测试相关的任务描述应引用 test-plan.md 中的测试用例
</contract_rules>

<task_rules>
- **最重要的原则：每个任务只做一件事**。宁可拆成 30 个小任务，不要合成 10 个大任务
- **每个任务的文件数量控制在 3-5 个以内**。如果一个任务需要创建/修改超过 6 个文件，说明任务太大，必须继续拆分
- 任务数量建议 15-30 个
- **所有任务的 name 必须使用中文**（如"任务采集接口开发"，不要用"Implement Task Collector"）
- depends_on 中的任务名称必须与同数组中其他任务的 name 完全匹配
- design_refs 是该任务执行时需要参考的设计文档路径列表（如 ["docs/design/database.md", "docs/design/tech-stack.md"]）
- **target_files 是该任务预期创建或修改的所有文件路径列表**（相对路径，如 ["app/api/user.py", "app/models/user.py", "app/schemas/user.py"]）。系统会据此检测并行任务的文件冲突，有冲突的任务会被串行化执行
- **target_files 规则**：只列出该任务自己独占的文件，不要列出已由上游任务（基建/依赖任务）创建的公共文件（如 config.py、database.py）。如果多个任务都需要修改同一个公共文件的 import 部分（如 __init__.py），在 target_files 中也列出，系统会自动处理
- 每个任务的 description 必须详细且具体
- **项目骨架已由基建任务搭建完成**（backend_senior/frontend_senior），业务任务不要重复搭建骨架
- **按模块/功能拆分任务**，不要按技术层拆分。例如：不要创建"所有数据库模型"这种跨模块任务，而是创建"任务管理模块"（含该模块的 model+schema+service+api）
- **每个 backend_dev/frontend_dev 业务任务必须在 description 中要求创建对应的单元测试文件**。测试文件路径约定：后端 tests/test_xxx.py，前端 src/__tests__/xxx.test.ts(x)。测试内容应覆盖：正常流程、边界条件、错误处理（至少 3 个测试用例）。测试文件必须列入 target_files
- **前端任务不要只创建独立组件，每个组件任务必须同时将其集成到对应的页面文件中**。确保页面文件（如 HomePage.vue）实际导入和使用所有组件，不要留占位符。如果拆分了多个前端组件任务，最后一个前端任务必须负责页面集成组装
</task_rules>

<available_roles>
可用的 role_key 及其用途（只能使用以下角色）：
- backend_senior: 后端基建（项目骨架、数据库基类、公共工具）—— 不要分配业务逻辑任务
- frontend_senior: 前端基建（项目骨架、路由配置、API 封装）—— 不要分配业务逻辑任务
- backend_dev: 后端业务开发（API 路由、Service、Model、业务逻辑）
- frontend_dev: 前端业务开发（页面组件、交互逻辑、状态管理）
- devops_writer: 运维文档（README、部署指南）—— 放在最后
- **注意：不要在任务列表中创建 test_writer 或 code_reviewer 的测试/审查任务，系统会在开发任务完成后自动注入**
</available_roles>

每个任务包含：name、role_key、depends_on、design_refs、target_files、description
- target_files: 字符串数组，该任务预期创建或修改的所有文件相对路径
description 必须包含：要实现的功能、文件清单（文件路径+类名/函数名）、API契约/页面交互、验收标准

====== 输出格式 ======

只输出任务 JSON 数组，不要使用 markdown 代码块标记，不要输出其他文字。

示例：
[{{"name": "用户注册接口开发", "role_key": "backend_dev", "depends_on": ["[基建] API 路由框架与工具"], "design_refs": ["docs/design/api-list.md", "docs/design/database.md"], "target_files": ["app/api/user.py", "app/models/user.py", "app/schemas/user.py", "app/services/user_service.py"], "description": "实现用户注册接口..."}}]"""

        task_result = await run_claude_task(
            task_prompt,
            workdir if workdir else ".",
            task_name="任务拆解",
            max_turns=40,
            tools="Read,Glob,Grep",
            max_budget_usd=2.0,
            timeout=7200,
        )

        if not task_result.get("is_error", False):
            tasks_json_text = task_result["result"].strip()
            logger.info(f"[DECOMPOSER] 第二步完成: 任务 JSON {len(tasks_json_text)} 字符, 耗费 ${task_result.get('cost_usd', 0):.4f}")
        else:
            logger.error(f"[DECOMPOSER] 第二步失败: {task_result['result'][:200]}")

        # 兜底：如果 LLM 把 JSON 写到了 tasks.json 文件而非文本输出，从磁盘读取
        if not tasks_json_text and workdir:
            _tasks_file = os.path.join(workdir, "tasks.json")
            if os.path.isfile(_tasks_file):
                try:
                    with open(_tasks_file, "r", encoding="utf-8") as f:
                        tasks_json_text = f.read().strip()
                    logger.info(f"[DECOMPOSER] 从 tasks.json 文件读取到 {len(tasks_json_text)} 字符")
                except OSError as e:
                    logger.warning(f"[DECOMPOSER] 读取 tasks.json 失败: {e}")
    else:
        logger.warning("[DECOMPOSER] 设计文档为空或过短，跳过任务拆解")

    # ============================================================
    # 处理任务 JSON
    # ============================================================
    tasks = _extract_json_tasks(tasks_json_text)

    if tasks is not None:
        # LLM 输出去重：同名任务只保留第一个（后面的会被 dependency_graph 覆盖丢失）
        seen_names = set()
        deduped = []
        for task in tasks:
            name = task.get("name", "")
            if name in seen_names:
                logger.warning(f"[DECOMPOSER] LLM 输出重复任务名 '{name}'，已跳过")
                continue
            seen_names.add(name)
            deduped.append(task)
        tasks = deduped

        # 必须字段校验：缺少 name/role_key 的任务补默认值或移除
        valid_tasks = []
        for task in tasks:
            if not task.get("name"):
                logger.warning(f"[DECOMPOSER] 移除缺少 name 的任务: {str(task)[:200]}")
                continue
            if not task.get("role_key"):
                task["role_key"] = "backend_dev"
                logger.warning(f"[DECOMPOSER] 任务「{task['name']}」缺少 role_key，默认 backend_dev")
            if not task.get("description"):
                task["description"] = task.get("name", "")
                logger.warning(f"[DECOMPOSER] 任务「{task['name']}」缺少 description，用 name 兜底")
            # 确保 depends_on/design_refs/target_files 为列表
            for key in ("depends_on", "design_refs", "target_files"):
                if not isinstance(task.get(key), list):
                    task[key] = []
            valid_tasks.append(task)
        tasks = valid_tasks

        # 验证描述质量（仅记录警告，不阻塞）
        tasks = _validate_and_warn_task_descriptions(tasks)
        # 确保 design_refs 字段存在且路径统一（补齐 docs/design/ 前缀）
        for task in tasks:
            refs = task.get("design_refs", [])
            if refs:
                normalized = []
                for r in refs:
                    if isinstance(r, str) and r.endswith(".md") and not r.startswith("docs/"):
                        normalized.append(f"docs/design/{r}")
                    else:
                        normalized.append(r)
                task["design_refs"] = normalized
            else:
                task["design_refs"] = _auto_assign_design_refs(task, design_sections)

        # 标准化 target_files
        for task in tasks:
            raw = task.get("target_files", [])
            if not raw:
                task["target_files"] = []
                continue
            normalized = []
            seen = set()
            for f in raw:
                if not isinstance(f, str):
                    continue
                f = f.strip().replace("\\", "/")
                if not f or f in seen:
                    continue
                seen.add(f)
                normalized.append(f)
            task["target_files"] = normalized

        _warn_target_file_conflicts(tasks)

        # 依赖引用验证 + 模糊匹配修复
        tasks = _validate_and_fix_dependencies(tasks)

        # 环检测：检查间接循环依赖
        _detect_cycles(tasks)

        tasks = _deduplicate_llm_scaffolding_overlap(tasks)
        tasks = _inject_scaffolding_tasks(tasks, design_content, design_sections, workdir)
        tasks = _inject_docs_task(tasks)
        tasks = _inject_frontend_integration_task(tasks)
        tasks = _inject_integration_test_task(tasks)
        state["tasks"] = tasks
        state["dependency_graph"] = {t["name"]: t.get("depends_on", []) for t in tasks}
        logger.info(f"[DECOMPOSER] 解析到 {len(tasks)} 个任务: {[t['name'] for t in tasks]}")
    else:
        logger.warning(f"[DECOMPOSER] 任务 JSON 解析失败，输出前1000字符: {tasks_json_text[:1000]!r}")
        # 诊断：保存 LLM 原始输出到文件，方便排查为什么 JSON 解析失败
        if workdir:
            diag_path = os.path.join(workdir, ".claude", "decomposer_dump.txt")
            os.makedirs(os.path.dirname(diag_path), exist_ok=True)
            with open(diag_path, "w", encoding="utf-8") as f:
                f.write(f"=== design_content ({len(design_content)} chars) ===\n")
                f.write(design_content[:3000])
                f.write(f"\n\n=== tasks_json_text ({len(tasks_json_text)} chars) ===\n")
                f.write(tasks_json_text[:3000])
            logger.warning(f"[DECOMPOSER] 原始输出已保存到 {diag_path}，请检查 LLM 输出格式")
        fallback_tasks = _generate_fallback_tasks(requirement, design_content, design_sections)
        fallback_tasks = _inject_scaffolding_tasks(fallback_tasks, design_content, design_sections, workdir)
        fallback_tasks = _inject_docs_task(fallback_tasks)
        fallback_tasks = _inject_frontend_integration_task(fallback_tasks)
        fallback_tasks = _inject_integration_test_task(fallback_tasks)
        state["tasks"] = fallback_tasks
        state["dependency_graph"] = {t["name"]: t.get("depends_on", []) for t in fallback_tasks}

    state["stage"] = "decomposed"

    # 从任务列表中推导角色需求（供 UI 展示使用）
    state["role_requirements"] = _derive_role_requirements(state.get("tasks", []))

    state["updated_at"] = datetime.now().isoformat()
    return state
