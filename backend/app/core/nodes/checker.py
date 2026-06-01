"""Checker 节点 - 制作者-检查者模式（程序化检查 + Claude Code 审查）"""
import asyncio
import logging
import os
import re
from app.core.state import CompanyState
from app.core.tools.sandbox import set_workdir, get_workdir

# 支持的源代码文件扩展名（用于文件质量检查、import 检查、字段一致性检查等）
SOURCE_CODE_EXTENSIONS = (
    ".py", ".ts", ".tsx", ".js", ".jsx", ".vue",
    ".go", ".java", ".rs", ".rb", ".php", ".cs", ".kt", ".swift",
    ".scala", ".ex", ".exs", ".c", ".cpp", ".h", ".hpp",
)

logger = logging.getLogger(__name__)

# ── 程序化静态检查 ──────────────────────────────────────────────


class CheckIssue:
    """单个检查问题"""
    __slots__ = ("severity", "category", "message")

    def __init__(self, severity: str, category: str, message: str):
        self.severity = severity  # critical / warning / info
        self.category = category  # file_missing / import_error / field_mismatch / empty_output / conflict
        self.message = message

    def __repr__(self):
        return f"[{self.severity.upper()}] ({self.category}) {self.message}"


def _extract_written_files(result: str) -> list[str]:
    """从任务结果中提取写入的文件路径列表"""
    paths = []
    # <<<FILE:path>>> / <<<EDIT:path>>> 标记
    paths.extend(re.findall(r'<<<(?:FILE|EDIT):(.+?)>>>', result))
    # file_write / file_edit 工具返回格式
    paths.extend(re.findall(r'(?:OK: 已写入|已编辑) (.+?) （', result))
    # [已写入文件: path] / [已编辑文件: path] 后处理格式
    paths.extend(re.findall(r'\[(?:已写入|已编辑)文件:\s*(.+?)\]', result))
    # 去重 + 标准化
    seen = set()
    normalized = []
    for p in paths:
        p = p.strip()
        # 统一路径分隔符
        p = p.replace("\\", "/")
        if p and p not in seen:
            seen.add(p)
            normalized.append(p)
    return normalized


def _check_output_not_empty(task_name: str, result: str) -> list[CheckIssue]:
    """检查任务输出是否为空或过短（表明任务可能未真正执行）"""
    issues = []
    if not result or not result.strip():
        issues.append(CheckIssue("critical", "empty_output",
            f"任务 '{task_name}' 的输出为空，任务可能未真正执行"))
        return issues

    # 检查是否有 file_write/file_edit 操作记录（即使文本短，写了文件也算有效产出）
    written_files = _extract_written_files(result)
    if len(written_files) >= 2:
        # 写了 2 个以上文件 → 认为有实质产出，不判 critical
        return issues

    text_len = len(result.strip())
    if text_len < 100:
        # 排除模拟模式
        if "[模拟]" not in result:
            issues.append(CheckIssue("critical", "empty_output",
                f"任务 '{task_name}' 的输出只有 {text_len} 字符且无文件写入记录，任务可能因迭代次数耗尽而未完成"))
    return issues


def _check_file_existence(task_name: str, result: str, workdir: str) -> list[CheckIssue]:
    """检查任务声称写入的文件是否实际存在于磁盘"""
    issues = []
    written_files = _extract_written_files(result)
    if not written_files:
        return issues

    missing = []
    for rel_path in written_files:
        abs_path = os.path.join(workdir, rel_path)
        if not os.path.isfile(abs_path):
            missing.append(rel_path)

    if missing:
        issues.append(CheckIssue("critical", "file_missing",
            f"任务 '{task_name}' 声称写入但文件不存在: {missing[:5]}{'...' if len(missing) > 5 else ''}"))
    return issues


def _check_source_file_quality(task_name: str, result: str, workdir: str) -> list[CheckIssue]:
    """检查源文件的基本质量：是否有实质内容（排除空壳文件）"""
    issues = []
    written_files = _extract_written_files(result)
    if not written_files:
        return issues

    empty_files = []
    tiny_files = []
    for rel_path in written_files:
        # 只检查源代码文件
        ext = os.path.splitext(rel_path)[1].lower()
        if ext not in SOURCE_CODE_EXTENSIONS:
            continue
        abs_path = os.path.join(workdir, rel_path)
        if not os.path.isfile(abs_path):
            continue
        try:
            size = os.path.getsize(abs_path)
            if size == 0:
                empty_files.append(rel_path)
            elif size < 50:
                # 读取内容检查是否只有注释/空行
                with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read().strip()
                # 去掉注释和空行后检查
                non_comment_lines = []
                for line in content.split("\n"):
                    stripped = line.strip()
                    if stripped and not stripped.startswith("#") and not stripped.startswith("//") and not stripped.startswith("*"):
                        non_comment_lines.append(stripped)
                if not non_comment_lines:
                    tiny_files.append(rel_path)
        except OSError:
            continue

    if empty_files:
        issues.append(CheckIssue("critical", "file_empty",
            f"任务 '{task_name}' 创建了空文件: {empty_files[:3]}"))
    if tiny_files:
        issues.append(CheckIssue("warning", "file_empty",
            f"任务 '{task_name}' 创建了几乎为空的源文件（只有注释/占位符）: {tiny_files[:3]}"))
    return issues


def _check_import_validity(task_name: str, result: str, workdir: str) -> list[CheckIssue]:
    """检查源文件的 import 是否引用了项目中不存在的模块（支持多语言）"""
    issues = []
    written_files = _extract_written_files(result)
    if not written_files:
        return issues

    # 检测项目中有哪些语言的源文件
    lang_exts = set(os.path.splitext(p)[1].lower() for p in written_files)

    # ── Python import 检查 ──
    if ".py" in lang_exts:
        py_files = [p for p in written_files if p.endswith(".py")]
        existing_modules = set()
        for root, dirs, files in os.walk(workdir):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "__pycache__", ".pytest_cache", ".git", "venv", ".venv")]
            for f in files:
                if f.endswith(".py"):
                    rel = os.path.relpath(os.path.join(root, f), workdir).replace("\\", "/")
                    rel = rel[:-3].replace("/", ".")
                    existing_modules.add(rel)

        for rel_path in py_files:
            abs_path = os.path.join(workdir, rel_path)
            if not os.path.isfile(abs_path):
                continue
            try:
                with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
            except OSError:
                continue
            local_imports = re.findall(r'^(?:from|import)\s+((?:app|src)\.\S+)', content, re.MULTILINE)
            broken = []
            for imp in local_imports:
                module = imp.split(" import ")[0].strip().split(",")[0].strip()
                found = False
                parts = module.split(".")
                for i in range(len(parts), 0, -1):
                    prefix = ".".join(parts[:i])
                    if prefix in existing_modules:
                        found = True
                        break
                if not found:
                    broken.append(module)
            if broken:
                issues.append(CheckIssue("warning", "import_error",
                    f"文件 {rel_path} 引用了可能不存在的项目内模块: {broken[:3]}{'...' if len(broken) > 3 else ''}"))

    # ── TypeScript/JavaScript 相对路径 import 检查 ──
    ts_js_exts = {".ts", ".tsx", ".js", ".jsx"}
    if lang_exts & ts_js_exts:
        existing_ts_files = set()
        for root, dirs, files in os.walk(workdir):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "__pycache__", ".pytest_cache", ".git", "dist", "build")]
            for f in files:
                ext = os.path.splitext(f)[1].lower()
                if ext in ts_js_exts:
                    rel = os.path.relpath(os.path.join(root, f), workdir).replace("\\", "/")
                    existing_ts_files.add(rel)
                    # 去掉扩展名也加入（import 可以不带扩展名）
                    existing_ts_files.add(rel.rsplit(".", 1)[0])

        ts_files = [p for p in written_files if os.path.splitext(p)[1].lower() in ts_js_exts]
        for rel_path in ts_files:
            abs_path = os.path.join(workdir, rel_path)
            if not os.path.isfile(abs_path):
                continue
            try:
                with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
            except OSError:
                continue
            # 提取相对路径 import（非 node_modules）
            relative_imports = re.findall(r"""import\s+.*?from\s+['"](\.\.?/[^'"]+)['"]""", content)
            file_dir = os.path.dirname(rel_path).replace("\\", "/")
            broken = []
            for imp_path in relative_imports:
                if imp_path.startswith("@/"):
                    continue  # 路径别名，跳过
                # 解析相对路径 → 转为项目内绝对路径
                resolved = os.path.normpath(f"{file_dir}/{imp_path}").replace("\\", "/")
                # 检查是否匹配（带或不带扩展名）
                found = resolved in existing_ts_files or any(
                    s.startswith(resolved + ".") or s.startswith(resolved + "/")
                    for s in existing_ts_files
                )
                if not found:
                    broken.append(imp_path)
            if broken:
                issues.append(CheckIssue("warning", "import_error",
                    f"文件 {rel_path} 引用了可能不存在的模块: {broken[:3]}{'...' if len(broken) > 3 else ''}"))

    # ── Java import 检查 ──
    if ".java" in lang_exts:
        java_files = [p for p in written_files if p.endswith(".java")]
        existing_packages = set()
        for root, dirs, files in os.walk(workdir):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "__pycache__", ".pytest_cache", ".git", "target")]
            for f in files:
                if f.endswith(".java"):
                    rel = os.path.relpath(os.path.join(root, f), workdir).replace("\\", "/")
                    # src/main/java/com/example/app/User.java → com.example.app.User
                    rel_no_ext = rel[:-5]
                    # 去掉 src/main/java/ 或 src/test/java/ 前缀
                    for prefix in ("src/main/java/", "src/test/java/", "src/"):
                        if rel_no_ext.startswith(prefix):
                            rel_no_ext = rel_no_ext[len(prefix):]
                            break
                    existing_packages.add(rel_no_ext.replace("/", "."))

        for rel_path in java_files:
            abs_path = os.path.join(workdir, rel_path)
            if not os.path.isfile(abs_path):
                continue
            try:
                with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
            except OSError:
                continue
            # 提取 Java import（仅项目内模块，跳过 java.*、javax.*、org.* 等 JDK/第三方）
            java_imports = re.findall(r'^import\s+(com\.|org\.|net\.|io\.)(\S+);', content, re.MULTILINE)
            broken = []
            for prefix, imp in java_imports:
                full_import = prefix + imp
                # 检查顶层包是否匹配项目结构
                top_pkg = full_import.split(".")[0] + "." + full_import.split(".")[1] if "." in full_import else full_import.split(".")[0]
                if any(p.startswith(top_pkg) for p in existing_packages):
                    found = False
                    parts = full_import.split(".")
                    for i in range(len(parts), 0, -1):
                        if ".".join(parts[:i]) in existing_packages:
                            found = True
                            break
                    if not found:
                        broken.append(full_import)
            if broken:
                issues.append(CheckIssue("warning", "import_error",
                    f"文件 {rel_path} 引用了可能不存在的项目内包: {broken[:3]}{'...' if len(broken) > 3 else ''}"))

    return issues


def _check_description_coverage(task_name: str, result: str, task_description: str) -> list[CheckIssue]:
    """检查任务产出是否覆盖了描述中的关键要求"""
    issues = []

    # 从任务描述中提取关键文件/模块名（通常是引号内的名称或特定关键词）
    # 例如："创建 auth.py"、"实现 UserService 类"、"编写 /api/v1/users 路由"
    mentioned_files = re.findall(r'["\'](\S+\.\w+)["\']', task_description)
    mentioned_classes = re.findall(r'(?:类|class)\s+(\w+)', task_description)
    mentioned_endpoints = re.findall(r'(/api/[^\s,"\'）)]+)', task_description)

    written_files = _extract_written_files(result)

    # 检查描述中提到的文件是否被创建
    missing_mentioned = []
    for mentioned in mentioned_files:
        found = False
        for written in written_files:
            if mentioned.replace("\\", "/") in written.replace("\\", "/") or written.replace("\\", "/") in mentioned.replace("\\", "/"):
                found = True
                break
        if not found:
            # 也检查文件名部分（路径可能不完全一致）
            fname = os.path.basename(mentioned)
            if not any(os.path.basename(w) == fname for w in written_files):
                missing_mentioned.append(mentioned)

    if missing_mentioned:
        issues.append(CheckIssue("warning", "description_coverage",
            f"任务描述中提到的文件未被创建: {missing_mentioned[:3]}。请确认是否遗漏了关键产出。"))

    # 检查端点关键词是否在结果中提及
    if mentioned_endpoints and result:
        for ep in mentioned_endpoints[:3]:
            # 简单检查路径关键字
            ep_keywords = [seg for seg in ep.split("/") if seg and seg not in ("api", "v1", "v2")]
            if ep_keywords:
                keyword = ep_keywords[-1]
                if keyword not in result and keyword not in " ".join(written_files):
                    issues.append(CheckIssue("info", "description_coverage",
                        f"任务描述中提到的端点 '{ep}' 在产出中未找到对应实现"))
                    break  # 只报告一次

    return issues


def _check_design_doc_coverage(task_name: str, result: str, workdir: str, design_refs: list[str]) -> list[CheckIssue]:
    """检查任务是否参考了指定的设计文档（design_refs）"""
    if not design_refs:
        return []

    issues = []
    # 从结果中检查是否引用了设计文档
    result_lower = result.lower() if result else ""
    unref_docs = []
    for ref in design_refs:
        # 提取纯文件名（去掉 docs/design/ 前缀和 .md 后缀）
        bare_name = ref.split("/")[-1].replace(".md", "")
        # 检查结果或写入的文件中是否有相关内容
        if bare_name not in result_lower and ref not in result_lower:
            unref_docs.append(ref)

    if unref_docs and len(unref_docs) >= len(design_refs):
        # 所有设计文档都未被引用 — 可能完全忽略了设计文档
        issues.append(CheckIssue("info", "design_coverage",
            f"任务可能未参考设计文档: {unref_docs[:3]}。请确认产出是否与设计一致。"))

    return issues


def _check_field_consistency(task_name: str, result: str, workdir: str) -> list[CheckIssue]:
    """检查契约文件中定义的字段名是否被源文件一致使用。

    核心逻辑：
    1. 读取 docs/design/contract.md，提取所有定义的字段名
    2. 扫描任务写入的 .py/.ts 文件中的所有 identifier
    3. 检查是否存在与契约字段名相似但不同的名称（如 bounty_amount vs reward_amount）
    """
    issues = []

    # 1. 读取契约文件
    contract_path = os.path.join(workdir, "docs", "design", "contract.md")
    if not os.path.isfile(contract_path):
        return []

    with open(contract_path, "r", encoding="utf-8", errors="replace") as f:
        contract = f.read()

    # 2. 提取契约中定义的字段名（Markdown 表格第二列）
    contract_fields = set()
    for line in contract.split("\n"):
        line = line.strip()
        if line.startswith("|") and not line.startswith("|--") and not line.startswith("| "):
            cells = [c.strip() for c in line.split("|")]
            if len(cells) >= 3:
                field_name = cells[1]
                if field_name and re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', field_name):
                    contract_fields.add(field_name)

    if not contract_fields:
        return []

    # 3. 扫描任务写入的源文件
    written_files = _extract_written_files(result)
    source_files = [p for p in written_files if os.path.splitext(p)[1].lower() in SOURCE_CODE_EXTENSIONS]
    if not source_files:
        return []

    for rel_path in source_files:
        abs_path = os.path.join(workdir, rel_path)
        if not os.path.isfile(abs_path):
            continue
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except OSError:
            continue

        # 提取文件中所有 identifier
        file_identifiers = set(re.findall(r'[a-zA-Z_][a-zA-Z0-9_]*', content))

        # 对每个契约字段，检查文件中是否有含相同后缀但不同前缀的变体
        for contract_field in contract_fields:
            if contract_field not in file_identifiers:
                continue

            parts = contract_field.split("_")
            if len(parts) < 2:
                continue

            suffix = "_".join(parts[1:])
            potential_conflicts = [
                ident for ident in file_identifiers
                if ident != contract_field
                and ident.endswith(suffix)
                and len(ident.split("_")) == len(parts)
                and len(ident) >= 4  # 排除过短的 identifier
            ]
            if potential_conflicts:
                issues.append(CheckIssue("warning", "field_mismatch",
                    f"文件 {rel_path}: 契约定义字段 '{contract_field}'，"
                    f"但文件中也使用了相似字段 {potential_conflicts}，"
                    f"请确认是否应该统一为契约中的字段名"))
                break  # 每个文件只报告一次

    return issues


def _check_cross_file_references(task_name: str, result: str, workdir: str) -> list[CheckIssue]:
    """检查跨文件属性/方法引用一致性。

    检测两类问题：
    1. 属性引用：settings.FIELD / obj.attr → 目标类是否定义了该属性
    2. 方法调用：obj.method_name() / service.method_name() → 目标类是否定义了该方法

    通过扫描 workdir 下所有源文件，构建 "模块路径 → 定义的属性/方法" 索引，
    然后对任务写入的文件检查每个引用是否存在于索引中。
    """
    issues = []

    written_files = _extract_written_files(result)
    py_files = [p for p in written_files if p.endswith(".py")]
    if not py_files:
        return issues

    # ── 构建全项目定义索引 ──
    # class_attrs: {"app.core.config.Settings": {"database_url", "redis_url", ...}}
    # class_methods: {"app.services.crawler_service.CrawlerService": {"execute_crawl", ...}}
    class_attrs: dict[str, set[str]] = {}
    class_methods: dict[str, set[str]] = {}

    for root, dirs, files in os.walk(workdir):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in (
            "node_modules", "__pycache__", ".pytest_cache", ".git", "venv", ".venv", "dist", "build", ".mypy_cache")]
        for f in files:
            if not f.endswith(".py"):
                continue
            abs_path = os.path.join(root, f)
            rel_path = os.path.relpath(abs_path, workdir).replace("\\", "/")
            module_path = rel_path[:-3].replace("/", ".")  # app/core/config.py → app.core.config
            try:
                with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
            except OSError:
                continue

            # 提取类定义
            for cls_match in re.finditer(r'^class\s+(\w+)', content, re.MULTILINE):
                cls_name = cls_match.group(1)
                full_path = f"{module_path}.{cls_name}"

                # 提取类体范围（简化：到下一个顶层 class/def 或文件结尾）
                cls_start = cls_match.end()
                # 找到类体结束位置
                cls_body = content[cls_start:]
                # 简单截取到下一个顶层定义或文件末尾
                lines = cls_body.split("\n")
                body_lines = []
                for line in lines:
                    stripped = line.strip()
                    if body_lines and (stripped.startswith("class ") or (stripped.startswith("def ") and not stripped.startswith("def _"))):
                        break
                    body_lines.append(line)
                cls_body = "\n".join(body_lines)

                # 提取属性赋值 (self.xxx = 或 顶层 xxx: str =)
                attrs = set()
                for attr_match in re.finditer(r'self\.(\w+)\s*=', cls_body):
                    attrs.add(attr_match.group(1))
                for attr_match in re.finditer(r'(\w+)\s*:\s*(?:str|int|float|bool|list|dict|Optional|Mapped|Any)', cls_body):
                    attrs.add(attr_match.group(1))
                # SQLAlchemy 声明式列: id = Column(Integer, ...) 或 id: Mapped[int] = mapped_column(...)
                for col_match in re.finditer(r'^(\w+)\s*[=:]\s*(?:Column|mapped_column|mapped)', cls_body, re.MULTILINE):
                    attrs.add(col_match.group(1))

                # 提取方法定义 (def xxx)
                methods = set()
                for method_match in re.finditer(r'def\s+(\w+)\s*\(', cls_body):
                    methods.add(method_match.group(1))

                if attrs:
                    class_attrs[full_path] = attrs
                if methods:
                    class_methods[full_path] = methods

    if not class_attrs and not class_methods:
        return issues

    # ── 检查每个写入文件的引用 ──
    # 动态属性白名单：ORM/Pydantic 框架动态生成的属性，不应报未定义
    _ORM_DYNAMIC_ATTRS = {
        # SQLAlchemy Base 通用属性
        "id", "created_at", "updated_at", "deleted_at",
        # Pydantic BaseModel 动态属性
        "model_fields", "model_config", "model_validate", "model_dump",
        "model_json_schema", "model_rebuild", "model_copy",
        # SQLAlchemy Session 常用属性
        "query", "add", "commit", "close", "execute", "scalar",
        "scalars", "refresh", "delete", "expire_all", "flush", "rollback",
        # SQLAlchemy Query 常用属性
        "filter", "all", "first", "one", "one_or_none", "count",
        "order_by", "limit", "offset", "join", "outerjoin", "group_by",
        "distinct", "options", "get", "exists",
        # SQLAlchemy Column 常用属性
        "column", "foreign_key", "unique", "nullable", "index", "default",
        "primary_key", "autoincrement", "server_default",
        # 常见 mixin 属性
        "__tablename__", "__table__", "__table_args__", "__mapper__",
        "metadata", "registry",
        # 异步相关
        "run_sync", "begin", "begin_nested", "connection",
        # Pydantic Field
        "Field", "field_validator", "model_validator",
        # FastAPI / Starlette
        "status_code", "response_model", "responses", "tags", "summary",
        "description", "deprecated",
    }

    for rel_path in py_files:
        abs_path = os.path.join(workdir, rel_path)
        if not os.path.isfile(abs_path):
            continue
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except OSError:
            continue

        broken_attrs = []
        broken_methods = []

        # 模式 1: from X import Y; ... Y.ZZZ 或 y_instance.zzz_method()
        for imp_match in re.finditer(r'from\s+([\w.]+)\s+import\s+(\w+)', content):
            module_path = imp_match.group(1)
            imported_name = imp_match.group(2)

            # 检查引用的属性: imported_name.ATTR
            for attr_ref in re.finditer(rf'{re.escape(imported_name)}\.(\w+)', content):
                attr_name = attr_ref.group(1)
                # 跳过常见合法模式
                if attr_name in ("__init__", "__name__", "__doc__", "__all__", "__class__", "__version__"):
                    continue
                # 跳过 ORM/Pydantic 动态属性
                if attr_name in _ORM_DYNAMIC_ATTRS:
                    continue
                # 在目标类中查找
                target = f"{module_path}.{imported_name}"
                if target in class_attrs and attr_name not in class_attrs[target]:
                    broken_attrs.append(f"{imported_name}.{attr_name}")

            # 检查调用的方法: imported_name.method_name()
            for call_match in re.finditer(rf'{re.escape(imported_name)}\.(\w+)\s*\(', content):
                method_name = call_match.group(1)
                if method_name.startswith("_"):
                    continue
                # 特殊方法
                if method_name in ("__init__", "__repr__", "__str__", "__eq__"):
                    continue
                # 跳过 ORM/Pydantic 动态方法
                if method_name in _ORM_DYNAMIC_ATTRS:
                    continue
                target = f"{module_path}.{imported_name}"
                if target in class_methods and method_name not in class_methods[target]:
                    broken_methods.append(f"{imported_name}.{method_name}()")

        # 模式 2: xxx_instance = XxxClass(); ... xxx_instance.method()
        for assign_match in re.finditer(r'(\w+)\s*=\s*(\w+)\s*\(', content):
            var_name = assign_match.group(1)
            cls_name = assign_match.group(2)
            # 跳过常见非类实例化
            if cls_name in ("get", "select", "print", "len", "range", "int", "str", "dict", "list"):
                continue
            # 在同文件中查找类定义
            file_module = rel_path[:-3].replace("/", ".")
            target_cls = f"{file_module}.{cls_name}"
            if target_cls not in class_methods:
                continue

            for call_match in re.finditer(rf'{re.escape(var_name)}\.(\w+)\s*\(', content):
                method_name = call_match.group(1)
                if method_name.startswith("_"):
                    continue
                # 跳过 ORM/Pydantic 动态方法
                if method_name in _ORM_DYNAMIC_ATTRS:
                    continue
                if target_cls in class_methods and method_name not in class_methods[target_cls]:
                    broken_methods.append(f"{var_name}.{method_name}()")

        if broken_attrs:
            issues.append(CheckIssue("critical", "attribute_not_found",
                f"文件 {rel_path} 引用了目标类中未定义的属性: {broken_attrs[:3]}{'...' if len(broken_attrs) > 3 else ''}"))

        if broken_methods:
            issues.append(CheckIssue("critical", "method_not_found",
                f"文件 {rel_path} 调用了目标类中未定义的方法: {broken_methods[:3]}{'...' if len(broken_methods) > 3 else ''}"))

    return issues


def _is_scaffolding_task(task_name: str, task: dict) -> bool:
    """判断是否为基建任务（排除 bug_fix 任务）。

    仅以下情况判定为基建任务：
    1. task._is_scaffolding == True
    2. 任务名以 [基建] 开头

    注意：仅凭 backend_senior/frontend_senior 角色**不**判定为基建任务，
    避免非基建的 senior 任务被误判。
    """
    if task.get("_is_scaffolding"):
        return True
    if task_name.startswith("[Bug修复]"):
        return False
    if task_name.startswith("[基建]"):
        return True
    return False


def _find_test_parent_task(task: dict, all_tasks: list[dict]) -> dict | None:
    """找到 test_writer 任务所依赖的原始 dev 任务。

    集成测试（integration_tester）依赖所有 dev 任务，无单一父任务，返回 None。
    """
    depends_on = task.get("depends_on", [])
    if not depends_on:
        return None
    # integration_tester 依赖所有 dev 任务，无法确定单一父任务
    if task.get("role_key") == "integration_tester":
        return None
    for dep_name in depends_on:
        parent = next((t for t in all_tasks if t["name"] == dep_name), None)
        if parent and parent.get("role_key") in ("backend_dev", "frontend_dev", "backend_senior", "frontend_senior"):
            return parent
    # fallback: 返回第一个依赖
    dep_name = depends_on[0]
    return next((t for t in all_tasks if t["name"] == dep_name), None)


def _find_bug_responsible_task(bug_message: str, all_tasks: list[dict]) -> dict | None:
    """根据 bug 描述确定负责修复的 dev 任务。

    策略：从 bug 描述中提取文件路径 → 匹配 dev 任务的 target_files；
    Fallback：关键词匹配（后端/前端）；最终 fallback：第一个 dev 任务。
    """
    for task in all_tasks:
        role = task.get("role_key", "")
        if role not in ("backend_dev", "frontend_dev", "backend_senior", "frontend_senior"):
            continue
        if task.get("_is_scaffolding") or task.get("_is_docs") or task.get("_is_test"):
            continue
        target_files = task.get("target_files", [])
        for f in target_files:
            if f in bug_message:
                return task

    # Fallback: 关键词匹配
    backend_keywords = ("API", "api", "后端", "backend", "500", "Internal Server", "数据库", "SQL", "server")
    frontend_keywords = ("页面", "前端", "frontend", "UI", "组件", "样式", "button", "router", "页面加载")
    if any(kw in bug_message for kw in backend_keywords):
        return next((t for t in all_tasks
                     if t.get("role_key") in ("backend_dev", "backend_senior")
                     and not t.get("_is_scaffolding") and not t.get("_is_test")), None)
    if any(kw in bug_message for kw in frontend_keywords):
        return next((t for t in all_tasks
                     if t.get("role_key") in ("frontend_dev", "frontend_senior")
                     and not t.get("_is_scaffolding") and not t.get("_is_test")), None)

    # 最终 fallback: 第一个 dev 任务
    return next((t for t in all_tasks
                 if t.get("role_key") in ("backend_dev", "frontend_dev", "backend_senior", "frontend_senior")
                 and not t.get("_is_scaffolding") and not t.get("_is_test")), None)


def _check_scaffolding_output(task_name: str, task: dict, result: str, workdir: str) -> list[CheckIssue]:
    """验证基建任务创建了必要的项目骨架文件。

    通过 _is_scaffolding 标记、任务名前缀 [基建] 或 role_key 识别基建任务。
    检查是否创建了入口文件（main.py/app.py 等）和足够的骨架文件数量。
    """
    issues = []
    if not _is_scaffolding_task(task_name, task):
        return issues

    written_files = _extract_written_files(result)
    if not written_files:
        issues.append(CheckIssue("critical", "empty_output",
            f"基建任务 '{task_name}' 没有创建任何文件"))
        return issues

    role = task.get("role_key", "")
    if role == "backend_senior":
        entry_patterns = ["main.py", "app.py", "Application.java", "main.go", "server.ts"]
        has_entry = any(any(p in f for p in entry_patterns) for f in written_files)
        if not has_entry:
            issues.append(CheckIssue("critical", "scaffolding_incomplete",
                f"后端基建 '{task_name}' 未创建项目入口文件 (如 main.py/app.py)。"
                f"已创建: {written_files[:5]}"))
        if len(written_files) < 3:
            issues.append(CheckIssue("warning", "scaffolding_thin",
                f"后端基建 '{task_name}' 仅创建 {len(written_files)} 个文件，骨架可能不完整"))
    elif role == "frontend_senior":
        config_patterns = ["package.json", "vite.config", "next.config"]
        has_config = any(any(p in f for p in config_patterns) for f in written_files)
        if not has_config:
            issues.append(CheckIssue("critical", "scaffolding_incomplete",
                f"前端基建 '{task_name}' 未创建包管理配置文件 (如 package.json)。"
                f"已创建: {written_files[:5]}"))
        if len(written_files) < 2:
            issues.append(CheckIssue("warning", "scaffolding_thin",
                f"前端基建 '{task_name}' 仅创建 {len(written_files)} 个文件，骨架可能不完整"))

    return issues


def _check_scaffolding_design_alignment(task_name: str, task: dict, result: str, workdir: str) -> list[CheckIssue]:
    """检查基建输出是否与设计文档中的技术选型一致。

    改进：不再在第一个匹配框架处 break，而是按任务域过滤，
    仅检查与任务角色域匹配的框架。
    """
    issues = []
    if not _is_scaffolding_task(task_name, task):
        return issues

    written_files = _extract_written_files(result)
    if not written_files:
        return issues

    tech_stack_path = os.path.join(workdir, "docs", "design", "tech-stack.md")
    if not os.path.isfile(tech_stack_path):
        return issues

    try:
        with open(tech_stack_path, "r", encoding="utf-8", errors="replace") as f:
            tech_content = f.read().lower()
    except Exception:
        return issues

    # 框架关键字 → (对应的典型项目文件, 域)
    framework_files = {
        "fastapi": (["main.py", "requirements.txt"], "backend"),
        "flask": (["app.py", "requirements.txt"], "backend"),
        "django": (["manage.py", "requirements.txt"], "backend"),
        "spring boot": (["pom.xml", "Application.java"], "backend"),
        "express": (["package.json", "server.ts", "app.ts"], "backend"),
        "vue": (["package.json", "vite.config"], "frontend"),
        "react": (["package.json", "vite.config"], "frontend"),
        "next.js": (["package.json", "next.config"], "frontend"),
        "gin": (["go.mod", "main.go"], "backend"),
    }

    role = task.get("role_key", "")
    # 从角色判断任务域
    if "frontend" in role:
        task_domain = "frontend"
    elif "backend" in role:
        task_domain = "backend"
    else:
        task_domain = "all"

    # 仅检查与任务域匹配的框架
    for framework, (expected_files, domain) in framework_files.items():
        if framework not in tech_content:
            continue
        # 跳过不匹配任务域的框架（前端任务不检查 fastapi，后端任务不检查 react）
        if domain != task_domain and task_domain != "all":
            continue
        has_any = any(any(ef in wf for ef in expected_files) for wf in written_files)
        if not has_any:
            issues.append(CheckIssue("warning", "scaffolding_mismatch",
                f"设计文档指定使用 {framework}，但基建任务未创建对应的典型项目文件"))

    return issues


# ── 技术栈违规文件映射 ──────────────────────────────────

_FORBIDDEN_EXTENSIONS: dict[str, set[str]] = {
    "java": {".py"},
    "python": {".java"},
    "go": {".py", ".java"},
    "typescript": {".py", ".java"},
}
_FORBIDDEN_FILES: dict[str, set[str]] = {
    "java": {"requirements.txt", "pyproject.toml", "ruff.toml", "conftest.py",
             "uvicorn", "pytest", "sqlalchemy", "fastapi", "flask"},
    "python": {"pom.xml", "build.gradle", "build.gradle.kts", "application.yml",
               "application.properties"},
    "go": {"requirements.txt", "pyproject.toml", "pom.xml", "main.py"},
    "typescript": {"requirements.txt", "pyproject.toml", "pom.xml", "main.py"},
}


def _check_tech_stack_compliance(
    task_name: str, task: dict, result: str, workdir: str
) -> list[CheckIssue]:
    """检查生成的代码是否符合声明的技术栈（语言、构建工具）。

    Java 项目中创建 .py 文件 = critical 失败。
    仅检查 backend 角色，且仅检查 design 中声明了技术栈的情况。
    """
    issues = []
    role = task.get("role_key", "")

    # 仅检查后端角色
    if "backend" not in role:
        return issues

    ts_path = os.path.join(workdir, "docs", "design", "tech-stack.md")
    if not os.path.isfile(ts_path):
        return issues

    try:
        from app.core.tech_stack import parse_tech_stack_from_file
        ts = parse_tech_stack_from_file(ts_path)
    except Exception:
        return issues

    if not ts or not ts.backend_language:
        return issues

    written_files = _extract_written_files(result)
    if not written_files:
        return issues

    lang = ts.backend_language.lower()
    forbidden_ext = _FORBIDDEN_EXTENSIONS.get(lang, set())
    forbidden_fnames = _FORBIDDEN_FILES.get(lang, set())

    # 检查错误语言的文件扩展名
    wrong_lang_files = []
    for f in written_files:
        f_lower = f.lower()
        # 跳过配置/文档类文件（docker-compose、.env 等不是语言特定的）
        _SKIP_PATTERNS = (".yml", ".yaml", ".md", ".txt", ".env", ".json",
                          ".xml", ".toml", ".ini", ".cfg", ".sh", ".bat",
                          "dockerfile", ".gitignore", ".dockerignore")
        if any(f_lower.endswith(p) for p in _SKIP_PATTERNS):
            continue
        # 检查文件扩展名
        for ext in forbidden_ext:
            if f_lower.endswith(ext):
                wrong_lang_files.append(f)
                break
        else:
            # 检查禁止的文件名模式
            for pattern in forbidden_fnames:
                if pattern in f_lower:
                    wrong_lang_files.append(f)
                    break

    if wrong_lang_files:
        unique = list(dict.fromkeys(wrong_lang_files))[:5]
        issues.append(CheckIssue(
            "critical",
            "tech_stack_violation",
            f"技术栈违规: 设计文档指定后端语言为 {lang}，但任务创建了错误语言/框架的文件: "
            f"{unique}。请使用 {lang} 技术栈重新实现。"
        ))

    return issues


def _check_secrets_leak(task_name: str, result: str, workdir: str) -> list[CheckIssue]:
    """扫描源文件中是否泄露了 API 密钥、密码等敏感信息"""
    issues = []
    written_files = _extract_written_files(result)
    if not written_files:
        return issues

    # 排除的模板/示例文件
    _TEMPLATE_PATTERNS = (".env.example", "config.example", "config.sample", ".env.template", ".env.sample")
    # 敏感信息正则
    _SECRET_PATTERNS = [
        (r'sk-[a-zA-Z0-9]{20,}', 'OpenAI API Key (sk-...)'),
        (r'AKIA[A-Z0-9]{16}', 'AWS Access Key (AKIA...)'),
        (r'(?i)(?:password|passwd|pwd)\s*=\s*["\'][^"\']{4,}["\']', '硬编码密码 (password=...)'),
        (r'(?i)(?:secret|token|api_key|apikey|private_key)\s*=\s*["\'][a-zA-Z0-9_\-]{16,}["\']', '硬编码密钥/Token'),
        (r'-----BEGIN (?:RSA |EC )?PRIVATE KEY-----', 'PEM 私钥'),
        (r'ghp_[a-zA-Z0-9]{36,}', 'GitHub Personal Access Token'),
        (r'glpat-[a-zA-Z0-9\-]{20,}', 'GitLab Personal Access Token'),
    ]

    for rel_path in written_files:
        lower_path = rel_path.lower()
        if any(lower_path.endswith(tp) for tp in _TEMPLATE_PATTERNS):
            continue
        ext = os.path.splitext(rel_path)[1].lower()
        if ext not in SOURCE_CODE_EXTENSIONS and ext not in (".env", ".yaml", ".yml", ".json", ".toml", ".ini", ".cfg", ".conf", ".properties"):
            continue

        abs_path = os.path.join(workdir, rel_path)
        if not os.path.isfile(abs_path):
            continue
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except OSError:
            continue

        for pattern, label in _SECRET_PATTERNS:
            matches = re.findall(pattern, content)
            if matches:
                issues.append(CheckIssue("critical", "secrets_leak",
                    f"文件 {rel_path} 包含敏感信息 ({label})，共 {len(matches)} 处匹配。请使用环境变量替代硬编码。"))
                break  # 每个文件只报告一次

    return issues


def _check_todo_residual(task_name: str, result: str, workdir: str) -> list[CheckIssue]:
    """扫描源文件中残留的 TODO/FIXME/HACK/XXX 标记"""
    issues = []
    written_files = _extract_written_files(result)
    if not written_files:
        return issues

    # 按语言分组的 TODO 匹配正则
    _TODO_PATTERNS = [
        (r'#\s*(?:TODO|FIXME|HACK|XXX)\b', ".py"),
        (r'//\s*(?:TODO|FIXME|HACK|XXX)\b', ".ts,.tsx,.js,.jsx,.java,.go,.rs,.c,.cpp,.kt"),
        (r'<!--\s*(?:TODO|FIXME|HACK|XXX)\b', ".vue,.html"),
    ]

    for rel_path in written_files:
        # 排除测试文件
        basename = os.path.basename(rel_path)
        if basename.startswith("test_") or basename.endswith("_test.py") or "_test." in basename:
            continue
        ext = os.path.splitext(rel_path)[1].lower()
        if ext not in SOURCE_CODE_EXTENSIONS:
            continue

        abs_path = os.path.join(workdir, rel_path)
        if not os.path.isfile(abs_path):
            continue
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except OSError:
            continue

        for pattern, exts in _TODO_PATTERNS:
            if ext not in exts.split(","):
                continue
            matches = re.findall(pattern, content)
            if matches:
                issues.append(CheckIssue("warning", "todo_residual",
                    f"文件 {rel_path} 包含 {len(matches)} 个 TODO/FIXME/HACK/XXX 标记，请在交付前处理或转化为正式的 issue"))
                break  # 每个文件只报告一次

    return issues


def _check_test_file_existence(task_name: str, result: str, workdir: str, task: dict) -> list[CheckIssue]:
    """检查开发任务是否创建了对应的测试文件"""
    issues = []
    role = task.get("role_key", "")
    if role not in ("backend_dev", "frontend_dev"):
        return issues
    if task.get("_is_scaffolding") or task.get("_is_docs"):
        return issues

    written_files = _extract_written_files(result)
    if not written_files:
        return issues

    # 检查是否有 test_ 前缀的测试文件
    has_test = False
    for wf in written_files:
        basename = os.path.basename(wf)
        if basename.startswith("test_") or "_test." in basename:
            has_test = True
            break

    if not has_test:
        issues.append(CheckIssue("info", "test_missing",
            f"开发任务 '{task_name}' 未创建对应的测试文件。建议在后续的测试任务中补充。"))

    return issues


def _check_test_task_scope(task_name: str, result: str, workdir: str, task: dict) -> list[CheckIssue]:
    """检测测试任务是否越界创建了非测试文件（业务代码）。"""
    issues = []
    role = task.get("role_key", "")
    if role != "test_writer":
        return issues

    written_files = _extract_written_files(result)
    if not written_files:
        return issues

    # 测试文件的特征：文件名含 test/spec/__tests__
    _TEST_INDICATORS = ("test_", "_test.", ".test.", ".spec.", "_spec.", "__tests__")
    # 非测试文件中允许的（配置/fixture 类）
    _ALLOWED_NON_TEST = ("conftest.py", "fixture", "mock", "stub", "setup.py", "pytest.ini", "jest.config", "vitest.config")

    non_test_files = []
    for wf in written_files:
        basename = os.path.basename(wf)
        # 跳过缓存/临时目录
        if any(cache in wf for cache in (".pytest_cache", "__pycache__", ".mypy_cache", "node_modules/.cache")):
            continue
        is_test = any(ind in basename.lower() for ind in _TEST_INDICATORS)
        is_allowed = any(allow in basename.lower() for allow in _ALLOWED_NON_TEST)
        if not is_test and not is_allowed:
            non_test_files.append(wf)

    if non_test_files:
        issues.append(CheckIssue(
            "critical", "test_scope_creep",
            f"测试任务 '{task_name}' 创建了非测试文件（业务代码），超出测试范围: {non_test_files[:5]}"
        ))
    return issues


def _check_lint_evidence(task_name: str, result: str, workdir: str, task: dict) -> list[CheckIssue]:
    """检查开发任务是否执行并报告了 lint 检查结果。"""
    issues = []
    role = task.get("role_key", "")
    if role not in ("backend_dev", "frontend_dev", "backend_senior", "frontend_senior"):
        return issues
    if task.get("_is_scaffolding") or task.get("_is_docs"):
        return issues

    result_lower = result.lower() if result else ""

    lint_indicators = [
        "ruff check", "ruff:", "flake8", "pylint",
        "eslint", "tsc --noemit", "tsc(error",
        "found 0 errors", "found 0 problems",
        "no issues found", "0 errors, 0 warnings",
        "checkstyle", "spotless", "pmd", "spotbugs",
        "./gradlew check", "build successful",
    ]
    has_lint = any(ind in result_lower for ind in lint_indicators)

    if not has_lint:
        backend_type = _detect_project_backend_type(workdir) if workdir else "unknown"
        if backend_type == "java":
            suggestion = "`./gradlew check` 或 `spotlessCheck`"
        elif backend_type == "go":
            suggestion = "`go vet ./...` 或 `golangci-lint run`"
        else:
            suggestion = "`ruff check .` 或 `eslint .`"
        issues.append(CheckIssue("info", "lint_not_run",
            f"任务 '{task_name}' 未报告 lint 检查结果。建议执行 {suggestion} 并报告输出。"))

    return issues


def _parse_lint_output(result: str) -> dict | None:
    """从任务结果中提取 lint 输出并结构化存储。

    返回格式: {"tool": "ruff|eslint|tsc", "summary": "X errors, Y warnings",
               "issues": [{"file": str, "line": int, "severity": str, "code": str, "message": str}]}
    """
    if not result:
        return None

    lint_data = None

    # ── Ruff 输出解析 ──
    # 格式: path:line:col: CODE message  或  path:line:col: [severity] message
    ruff_matches = re.findall(
        r'([^\s:]+\.py):(\d+):\d+:\s+(?:([A-Z]{1,4}\d+)\s+)?(\S.+)',
        result,
    )
    if ruff_matches:
        issues = []
        error_count = 0
        warning_count = 0
        for filepath, line, code, message in ruff_matches:
            severity = "warning"
            if code and code.startswith(("F", "E9", "E")):
                severity = "error"
                error_count += 1
            else:
                warning_count += 1
            issues.append({
                "file": filepath.replace("\\", "/"),
                "line": int(line),
                "severity": severity,
                "code": code or "",
                "message": message.strip(),
            })
        lint_data = {
            "tool": "ruff",
            "summary": f"{error_count} errors, {warning_count} warnings",
            "issues": issues[:50],  # 限制数量
        }

    # ── ESLint 输出解析 ──
    # 格式: path\n  line:col  error/warning  message
    if not lint_data:
        eslint_matches = re.findall(
            r'([^\s:]+\.(?:ts|tsx|js|jsx|vue))\n\s*(\d+):\d+\s+(error|warning)\s+(.+)',
            result,
        )
        if eslint_matches:
            issues = []
            error_count = 0
            warning_count = 0
            for filepath, line, severity, message in eslint_matches:
                if severity == "error":
                    error_count += 1
                else:
                    warning_count += 1
                issues.append({
                    "file": filepath.replace("\\", "/"),
                    "line": int(line),
                    "severity": severity,
                    "code": "",
                    "message": message.strip(),
                })
            lint_data = {
                "tool": "eslint",
                "summary": f"{error_count} errors, {warning_count} warnings",
                "issues": issues[:50],
            }

    # ── TypeScript 编译器输出解析 ──
    if not lint_data:
        tsc_matches = re.findall(
            r'([^\s(]+\.tsx?)\((\d+),\d+\):\s+(error|warning)\s+(TS\d+):\s+(.+)',
            result,
        )
        if tsc_matches:
            issues = []
            error_count = 0
            warning_count = 0
            for filepath, line, severity, code, message in tsc_matches:
                if severity == "error":
                    error_count += 1
                else:
                    warning_count += 1
                issues.append({
                    "file": filepath.replace("\\", "/"),
                    "line": int(line),
                    "severity": severity,
                    "code": code,
                    "message": message.strip(),
                })
            lint_data = {
                "tool": "tsc",
                "summary": f"{error_count} errors, {warning_count} warnings",
                "issues": issues[:50],
            }

    return lint_data


def _check_security_basics(task_name: str, result: str, workdir: str, task: dict) -> list[CheckIssue]:
    """检查后端基建完成后是否创建了安全基础设施"""
    issues = []
    role = task.get("role_key", "")
    if role != "backend_senior":
        return issues
    if "安全" not in task_name:
        return issues
    # 检查 security/ 目录或安全相关文件是否存在
    if not workdir or not os.path.isdir(workdir):
        return issues
    security_found = False
    for root, dirs, files in os.walk(workdir):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "node_modules", ".venv")]
        for f in files:
            rel = os.path.relpath(os.path.join(root, f), workdir).replace("\\", "/")
            if "security" in rel.lower() or "auth" in rel.lower():
                security_found = True
                break
        if security_found:
            break
    if not security_found:
        issues.append(CheckIssue(
            severity="warning",
            category="file_missing",
            message=f"安全基建任务 '{task_name}' 未创建 security/ 或 auth 相关文件",
        ))
    # 检查 CORS 配置
    py_files = [f for f in _extract_written_files(result) if f.endswith(".py")]
    for rel in py_files[:20]:
        abs_path = os.path.join(workdir, rel)
        if not os.path.isfile(abs_path):
            continue
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
            if 'allow_origins=["*"]' in content or "allow_origins = ['*']" in content:
                issues.append(CheckIssue(
                    severity="warning",
                    category="security",
                    message=f"CORS 配置过于宽松（allow_origins=['*']）在 {rel}",
                ))
        except OSError:
            pass
    return issues


def _check_test_infrastructure(task_name: str, result: str, workdir: str, task: dict) -> list[CheckIssue]:
    """检查测试基建任务完成后测试基础设施是否就绪"""
    issues = []
    if not task.get("_is_scaffolding"):
        return issues
    if "测试" not in task_name and "test" not in task_name.lower():
        return issues
    if not workdir or not os.path.isdir(workdir):
        return issues
    has_conftest = os.path.isfile(os.path.join(workdir, "tests", "conftest.py"))
    has_pytest_cfg = os.path.isfile(os.path.join(workdir, "pyproject.toml"))
    if not has_conftest:
        issues.append(CheckIssue(
            severity="warning",
            category="file_missing",
            message="测试基建完成后 tests/conftest.py 不存在",
        ))
    if not has_pytest_cfg:
        issues.append(CheckIssue(
            severity="info",
            category="file_missing",
            message="pyproject.toml 不存在，无法验证 pytest 配置",
        ))
    return issues


def _check_makefile_exists(task_name: str, result: str, workdir: str, task: dict) -> list[CheckIssue]:
    """检查 devops 任务完成后 Makefile 是否存在"""
    issues = []
    role = task.get("role_key", "")
    if role != "devops_writer":
        return issues
    if not workdir or not os.path.isdir(workdir):
        return issues
    if not os.path.isfile(os.path.join(workdir, "Makefile")):
        issues.append(CheckIssue(
            severity="warning",
            category="file_missing",
            message="运维任务完成后 Makefile 不存在",
        ))
    else:
        # 检查标准 target
        try:
            with open(os.path.join(workdir, "Makefile"), "r", encoding="utf-8", errors="replace") as f:
                content = f.read().lower()
            required = ["test", "lint", "dev"]
            missing = [t for t in required if t not in content]
            if missing:
                issues.append(CheckIssue(
                    severity="info",
                    category="file_missing",
                    message=f"Makefile 缺少标准 target: {missing}",
                ))
        except OSError:
            pass
    return issues


def _detect_project_backend_type(workdir: str) -> str:
    """检测项目后端技术栈类型: 'python' / 'java' / 'go' / 'unknown'"""
    if not workdir or not os.path.isdir(workdir):
        return "unknown"
    java_indicators = [
        os.path.isfile(os.path.join(workdir, "build.gradle.kts")),
        os.path.isfile(os.path.join(workdir, "build.gradle")),
        os.path.isfile(os.path.join(workdir, "pom.xml")),
    ]
    if any(java_indicators):
        return "java"
    go_indicators = [
        os.path.isfile(os.path.join(workdir, "go.mod")),
    ]
    if any(go_indicators):
        return "go"
    python_indicators = [
        os.path.isfile(os.path.join(workdir, "requirements.txt")),
        os.path.isfile(os.path.join(workdir, "pyproject.toml")),
        os.path.isfile(os.path.join(workdir, "alembic.ini")),
        os.path.isfile(os.path.join(workdir, "manage.py")),
    ]
    if any(python_indicators):
        return "python"
    return "unknown"


def _check_java_config_consistency(task_name: str, result: str, workdir: str, task: dict) -> list[CheckIssue]:
    """检查 Java 项目的跨配置文件一致性：编译版本 vs 运行时版本"""
    issues = []
    if not workdir or not os.path.isdir(workdir):
        return issues
    backend_type = _detect_project_backend_type(workdir)
    if backend_type != "java":
        return issues
    role = task.get("role_key", "")
    if role not in ("backend_senior", "backend_dev", "devops_writer"):
        return issues

    gradle_versions = set()
    for gradle_file in ("build.gradle.kts", "build.gradle"):
        gpath = os.path.join(workdir, gradle_file)
        if os.path.isfile(gpath):
            try:
                with open(gpath, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
                for m in re.finditer(r'(?:sourceCompatibility|targetCompatibility|JavaVersion\.VERSION_)(\d+)', content):
                    gradle_versions.add(int(m.group(1)))
            except OSError:
                pass

    docker_java_version = None
    for docker_file in ("Dockerfile", "docker/Dockerfile", "deploy/Dockerfile"):
        dpath = os.path.join(workdir, docker_file)
        if os.path.isfile(dpath):
            try:
                with open(dpath, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
                m = re.search(r'FROM\s+\S*temurin[:\s]*(\d+)', content)
                if not m:
                    m = re.search(r'FROM\s+\S*openjdk[:\s]*(\d+)', content)
                if not m:
                    m = re.search(r'FROM\s+\S*java[:\s]*(\d+)', content)
                if m:
                    docker_java_version = int(m.group(1))
            except OSError:
                pass
            break

    if gradle_versions and docker_java_version:
        for gv in gradle_versions:
            if gv != docker_java_version:
                issues.append(CheckIssue("warning", "config_error",
                    f"Java 版本不一致: build.gradle 编译 Java {gv}，Dockerfile 运行 Java {docker_java_version}"))

    return issues


def _check_alembic_configured(task_name: str, result: str, workdir: str, task: dict) -> list[CheckIssue]:
    """检查 Alembic 迁移是否已配置（仅 Python 项目）"""
    issues = []
    if not workdir or not os.path.isdir(workdir):
        return issues
    backend_type = _detect_project_backend_type(workdir)
    if backend_type != "python":
        return issues
    has_alembic_ini = os.path.isfile(os.path.join(workdir, "alembic.ini"))
    has_versions = os.path.isdir(os.path.join(workdir, "alembic", "versions"))
    if not has_alembic_ini:
        issues.append(CheckIssue(
            severity="warning",
            category="file_missing",
            message="alembic.ini 不存在，数据库迁移未配置",
        ))
    elif not has_versions:
        issues.append(CheckIssue(
            severity="info",
            category="file_missing",
            message="alembic/versions/ 目录不存在",
        ))
    return issues


def _check_structured_logging(task_name: str, result: str, workdir: str, task: dict) -> list[CheckIssue]:
    """检查项目是否使用了结构化日志（structlog 或 JSON 格式 logging）"""
    issues = []
    if not workdir or not os.path.isdir(workdir):
        return issues
    py_files = [f for f in _extract_written_files(result) if f.endswith(".py")]
    if not py_files:
        return issues
    has_structlog = False
    has_json_logging = False
    for rel in py_files[:30]:
        abs_path = os.path.join(workdir, rel)
        if not os.path.isfile(abs_path):
            continue
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
            if "structlog" in content:
                has_structlog = True
                break
            if "json" in content.lower() and ("logging" in content.lower()):
                has_json_logging = True
        except OSError:
            pass
    if not has_structlog and not has_json_logging:
        issues.append(CheckIssue(
            severity="info",
            category="file_missing",
            message="项目未使用结构化日志（建议使用 structlog 或 JSON 格式 logging）",
        ))
    return issues


def _check_env_consistency(task_name: str, result: str, workdir: str, task: dict) -> list[CheckIssue]:
    """检查 .env 配置一致性：Settings extra='ignore'、VITE_API_KEY 同步、CORS_ORIGINS"""
    issues = []
    if not workdir or not os.path.isdir(workdir):
        return issues

    role = task.get("role_key", "")
    is_security_task = role == "backend_senior" and task.get("_is_scaffolding")

    # 1. Settings(BaseSettings) 是否配置了 extra="ignore"
    config_file = os.path.join(workdir, "app", "config.py")
    if not os.path.isfile(config_file):
        config_file = os.path.join(workdir, "config.py")
    if os.path.isfile(config_file):
        try:
            with open(config_file, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
            if "BaseSettings" in content and 'extra="ignore"' not in content and "extra='ignore'" not in content:
                issues.append(CheckIssue(
                    severity="warning",
                    category="config_error",
                    message="Settings(BaseSettings) 缺少 extra='ignore'，前端 VITE_* 环境变量会导致启动崩溃",
                ))
        except OSError:
            pass

    # 2. .env.example 是否包含前端代码引用的 VITE_* 变量
    env_example = os.path.join(workdir, ".env.example")
    if os.path.isfile(env_example):
        try:
            with open(env_example, "r", encoding="utf-8", errors="replace") as f:
                env_content = f.read()
            env_keys = {line.split("=", 1)[0].strip() for line in env_content.splitlines()
                         if "=" in line and not line.strip().startswith("#")}

            vite_refs = set()
            for root, dirs, files in os.walk(workdir):
                dirs[:] = [d for d in dirs if d not in ("node_modules", ".git", "dist", "__pycache__", ".venv")]
                for fname in files:
                    if not fname.endswith((".ts", ".tsx", ".js", ".vue")):
                        continue
                    fpath = os.path.join(root, fname)
                    try:
                        with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                            fcontent = f.read()
                        for match in re.finditer(r'import\.meta\.env\.(\w+)', fcontent):
                            vite_refs.add(f"VITE_{match.group(1)}")
                    except OSError:
                        pass

            missing_vite = vite_refs - env_keys
            if missing_vite:
                issues.append(CheckIssue(
                    severity="warning",
                    category="config_error",
                    message=f".env.example 缺少前端环境变量: {sorted(missing_vite)}",
                ))
        except OSError:
            pass

    # 3. CORS_ORIGINS 是否包含前端 dev 端口
    if is_security_task and os.path.isfile(env_example):
        try:
            with open(env_example, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
            if "CORS_ORIGINS" in content and "5173" not in content:
                issues.append(CheckIssue(
                    severity="warning",
                    category="config_error",
                    message="CORS_ORIGINS 未包含前端默认 dev 端口 localhost:5173",
                ))
        except OSError:
            pass

    return issues


def _check_build_path_consistency(task_name: str, result: str, workdir: str, task: dict) -> list[CheckIssue]:
    """检查构建/部署路径一致性：docker-compose → Dockerfile、Makefile cd 路径"""
    issues = []
    if not workdir or not os.path.isdir(workdir):
        return issues

    # 1. docker-compose.yml 引用的 Dockerfile 是否存在
    compose_file = os.path.join(workdir, "docker-compose.yml")
    if os.path.isfile(compose_file):
        try:
            with open(compose_file, "r", encoding="utf-8", errors="replace") as f:
                compose_content = f.read()
            dockerfile_refs = re.findall(r'dockerfile:\s*([^\s#\n]+)', compose_content, re.IGNORECASE)
            for ref in dockerfile_refs:
                abs_ref = os.path.join(workdir, ref)
                if not os.path.isfile(abs_ref):
                    issues.append(CheckIssue(
                        severity="warning",
                        category="config_error",
                        message=f"docker-compose.yml 引用的 Dockerfile 不存在: {ref}",
                    ))
        except OSError:
            pass

    # 2. Makefile 中 cd 引用的目录是否存在
    role = task.get("role_key", "")
    if role == "devops_writer":
        makefile = os.path.join(workdir, "Makefile")
        if os.path.isfile(makefile):
            try:
                with open(makefile, "r", encoding="utf-8", errors="replace") as f:
                    make_content = f.read()
                cd_targets = re.findall(r'\bcd\s+(\S+)', make_content)
                for cd_path in cd_targets:
                    if cd_path.startswith("$") or cd_path.startswith("("):
                        continue
                    abs_cd = os.path.join(workdir, cd_path)
                    if not os.path.isdir(abs_cd):
                        issues.append(CheckIssue(
                            severity="warning",
                            category="config_error",
                            message=f"Makefile 中 cd {cd_path} 引用的目录不存在",
                        ))
            except OSError:
                pass

    return issues


def _check_vite_proxy_port(task_name: str, result: str, workdir: str, task: dict) -> list[CheckIssue]:
    """检查 Vite 代理端口是否与后端监听端口一致"""
    issues = []
    if not workdir or not os.path.isdir(workdir):
        return issues

    vite_config = None
    for candidate in ("vite.config.ts", "vite.config.js"):
        p = os.path.join(workdir, candidate)
        if os.path.isfile(p):
            vite_config = p
            break
    if not vite_config:
        return issues

    # 从 main.py 或 app/main.py 提取后端端口
    backend_port = None
    for port_file in (
        os.path.join(workdir, "main.py"),
        os.path.join(workdir, "app", "main.py"),
    ):
        if os.path.isfile(port_file):
            try:
                with open(port_file, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
                m = re.search(r'port\s*=\s*(\d+)', content)
                if m:
                    backend_port = int(m.group(1))
                    break
            except OSError:
                pass

    if backend_port is None:
        return issues

    try:
        with open(vite_config, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        proxy_match = re.search(r"target:\s*['\"]http://localhost:(\d+)", content)
        if proxy_match:
            proxy_port = int(proxy_match.group(1))
            if proxy_port != backend_port:
                issues.append(CheckIssue(
                    severity="warning",
                    category="config_error",
                    message=f"Vite proxy 端口 ({proxy_port}) 与后端端口 ({backend_port}) 不一致",
                ))
    except OSError:
        pass

    return issues


def _check_env_example_coverage(task_name: str, result: str, workdir: str, task: dict) -> list[CheckIssue]:
    """检查 .env.example 覆盖度：对比 Settings 类字段与 .env.example"""
    issues = []
    if not workdir or not os.path.isdir(workdir):
        return issues

    env_example = os.path.join(workdir, ".env.example")
    if not os.path.isfile(env_example):
        return issues

    role = task.get("role_key", "")
    if role not in ("backend_senior", "devops_writer"):
        return issues

    try:
        with open(env_example, "r", encoding="utf-8", errors="replace") as f:
            env_content = f.read()
        env_keys = set()
        for line in env_content.splitlines():
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                env_keys.add(line.split("=", 1)[0].strip())
    except OSError:
        return issues

    # 从 Settings 类定义中提取字段名
    required_keys = set()
    for root, dirs, files in os.walk(workdir):
        dirs[:] = [d for d in dirs if d not in ("node_modules", ".git", "dist", "__pycache__", ".venv")]
        for fname in files:
            if not fname.endswith(".py"):
                continue
            fpath = os.path.join(root, fname)
            if "test" in fpath or "env.example" in fpath:
                continue
            try:
                with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                    fcontent = f.read()
                if "BaseSettings" in fcontent:
                    for field_match in re.finditer(r'^(\w+)\s*[:=]', fcontent, re.MULTILINE):
                        fn = field_match.group(1)
                        if fn and fn[0].isupper() and not fn.startswith("_"):
                            required_keys.add(fn)
            except OSError:
                pass

    missing = required_keys - env_keys
    if missing:
        issues.append(CheckIssue(
            severity="info",
            category="config_error",
            message=f".env.example 缺少后端配置项: {sorted(missing)}",
        ))

    return issues


def _check_openapi_path_consistency(task_name: str, result: str, workdir: str, task: dict) -> list[CheckIssue]:
    """检查后端路由定义是否与 openapi.yaml 中的路径一致。"""
    issues = []
    if not workdir or not os.path.isdir(workdir):
        return issues

    openapi_path = os.path.join(workdir, "docs", "design", "openapi.yaml")
    if not os.path.isfile(openapi_path):
        return issues

    role = task.get("role_key", "")
    if "backend" not in role and "full_stack" not in role:
        return issues

    import yaml

    try:
        with open(openapi_path, "r", encoding="utf-8") as f:
            spec = yaml.safe_load(f)
    except Exception:
        return issues

    if not spec or "paths" not in spec:
        return issues

    # 收集 openapi 中定义的所有路径
    openapi_paths = set()
    for path in spec["paths"]:
        openapi_paths.add(path)

    # 扫描后端路由文件中的路径定义
    backend_routes = set()
    skip_dirs = ("node_modules", ".git", "dist", "__pycache__", ".venv", "tests", "__tests__")
    for root, dirs, files in os.walk(workdir):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        for fname in files:
            if not fname.endswith(".py"):
                continue
            fpath = os.path.join(root, fname)
            if "test" in fpath.lower():
                continue
            try:
                with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
                # 匹配 @router.get("/path") 或 @app.get("/path") 或 APIRouter prefix
                for m in re.finditer(r'@[a-zA-Z_]+\.(?:get|post|put|delete|patch)\(\s*["\']([^"\']+)', content):
                    route_path = m.group(1)
                    if route_path.startswith("/"):
                        backend_routes.add(route_path)
            except OSError:
                pass

    # 检查 openapi 中定义但后端代码中找不到的路径
    missing_in_backend = []
    for oapi_path in openapi_paths:
        # 将 openapi 路径去掉版本前缀做模糊匹配
        simple_path = re.sub(r'/api/v\d+/', '/', oapi_path)
        found = False
        for br in backend_routes:
            br_simple = re.sub(r'/api/v\d+/', '/', br)
            if br_simple == simple_path or br == oapi_path:
                found = True
                break
        if not found and backend_routes:  # 只在后端确实有路由时才报告
            missing_in_backend.append(oapi_path)

    if missing_in_backend and len(missing_in_backend) <= 5:
        issues.append(CheckIssue(
            severity="warning",
            category="contract_mismatch",
            message=f"OpenAPI 中定义但后端路由未找到: {missing_in_backend}",
        ))

    return issues


def _check_response_schema_consistency(task_name: str, result: str, workdir: str, task: dict) -> list[CheckIssue]:
    """检查后端 Schema 定义是否包含 openapi.yaml 中定义的关键字段。"""
    issues = []
    if not workdir or not os.path.isdir(workdir):
        return issues

    openapi_path = os.path.join(workdir, "docs", "design", "openapi.yaml")
    if not os.path.isfile(openapi_path):
        return issues

    role = task.get("role_key", "")
    if "backend" not in role and "full_stack" not in role:
        return issues

    import yaml

    try:
        with open(openapi_path, "r", encoding="utf-8") as f:
            spec = yaml.safe_load(f)
    except Exception:
        return issues

    schemas = spec.get("components", {}).get("schemas", {}) if spec else {}
    if not schemas:
        return issues

    # 从 openapi schemas 提取实体字段名
    openapi_fields: dict[str, set[str]] = {}
    for schema_name, schema_def in schemas.items():
        props = schema_def.get("properties", {})
        if props:
            openapi_fields[schema_name] = set(props.keys())

    if not openapi_fields:
        return issues

    # 扫描后端 schemas/models 文件
    skip_dirs = ("node_modules", ".git", "dist", "__pycache__", ".venv", "tests", "__tests__", "build", ".gradle", "target")
    backend_classes: dict[str, set[str]] = {}
    backend_type = _detect_project_backend_type(workdir)
    for root, dirs, files in os.walk(workdir):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        for fname in files:
            fpath = os.path.join(root, fname)
            if "test" in fpath.lower():
                continue
            try:
                with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
            except OSError:
                continue

            if backend_type == "java" and fname.endswith(".java"):
                # Java: @Entity / DTO / record 类
                for cls_match in re.finditer(r'(?:public\s+)?(?:class|record)\s+(\w+)', content):
                    cls_name = cls_match.group(1)
                    cls_fields = set()
                    # Java 字段: private Type fieldName;
                    for fld_match in re.finditer(r'(?:private|protected)\s+\w+(?:<[^>]+>)?\s+(\w+)\s*[;=]', content):
                        cls_fields.add(fld_match.group(1))
                    # record 字段: record Foo(String bar, int baz)
                    for rec_match in re.finditer(r'record\s+\w+\s*\(([^)]+)\)', content):
                        for param in rec_match.group(1).split(","):
                            parts = param.strip().split()
                            if len(parts) >= 2:
                                cls_fields.add(parts[-1])
                    if cls_fields:
                        backend_classes[cls_name] = cls_fields

            elif fname.endswith(".py"):
                # Python: Pydantic BaseModel / SQLAlchemy Base
                for cls_match in re.finditer(r'class\s+(\w+)\s*(?:\(.*?(?:BaseModel|Base)\)?).*?:', content):
                    cls_name = cls_match.group(1)
                    cls_fields = set()
                    cls_body_start = cls_match.end()
                    cls_body = content[cls_body_start:cls_body_start + 3000]
                    for fld_match in re.finditer(r'^\s+(\w+)\s*[:=]', cls_body, re.MULTILINE):
                        fn = fld_match.group(1)
                        if fn and not fn.startswith("_") and fn[0].islower():
                            cls_fields.add(fn)
                    if cls_fields:
                        backend_classes[cls_name] = cls_fields

    # 比较：检查 openapi schema 字段是否在后端类中有对应
    missing_fields = []
    for schema_name, expected_fields in openapi_fields.items():
        # 找匹配的后端类（去掉 Request/Response 后缀）
        base_name = schema_name.replace("Request", "").replace("Response", "").replace("List", "")
        matched_cls = None
        for cls_name in backend_classes:
            if cls_name == base_name or cls_name in schema_name or schema_name in cls_name:
                matched_cls = cls_name
                break

        if matched_cls:
            actual_fields = backend_classes[matched_cls]
            missing = expected_fields - actual_fields
            if missing:
                missing_fields.append(f"{schema_name}: 缺少 {sorted(missing)}")

    if missing_fields and len(missing_fields) <= 5:
        issues.append(CheckIssue(
            severity="info",
            category="contract_mismatch",
            message=f"后端 Schema 字段可能与 OpenAPI 不一致: {'; '.join(missing_fields)}",
        ))

    return issues


def _check_frontend_api_consistency(task_name: str, result: str, workdir: str, task: dict) -> list[CheckIssue]:
    """检查前端 API 封装中的路径是否与 openapi.yaml 一致。"""
    issues = []
    if not workdir or not os.path.isdir(workdir):
        return issues

    openapi_path = os.path.join(workdir, "docs", "design", "openapi.yaml")
    if not os.path.isfile(openapi_path):
        return issues

    role = task.get("role_key", "")
    if "frontend" not in role:
        return issues

    import yaml

    try:
        with open(openapi_path, "r", encoding="utf-8") as f:
            spec = yaml.safe_load(f)
    except Exception:
        return issues

    if not spec or "paths" not in spec:
        return issues

    openapi_paths = set(spec["paths"].keys())

    # 扫描前端 API 封装文件
    frontend_api_paths = set()
    skip_dirs = ("node_modules", ".git", "dist", "__pycache__", ".venv")
    src_dir = os.path.join(workdir, "src")
    if not os.path.isdir(src_dir):
        return issues

    for root, dirs, files in os.walk(src_dir):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        for fname in files:
            if not (fname.endswith(".ts") or fname.endswith(".tsx")):
                continue
            fpath = os.path.join(root, fname)
            if "test" in fpath.lower():
                continue
            try:
                with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
                # 匹配 api.get("/path"), api.post("/path"), fetch("/path"), axios.get("/path")
                for m in re.finditer(r'(?:api|axios|fetch)\.(?:get|post|put|delete|patch)\(\s*["\']([^"\']+)', content):
                    frontend_api_paths.add(m.group(1))
            except OSError:
                pass

    if not frontend_api_paths:
        return issues

    # 检查前端调用了但 openapi 中不存在的路径
    unknown_paths = []
    for fp in frontend_api_paths:
        if fp in openapi_paths:
            continue
        # 模糊匹配（去掉版本前缀）
        fp_simple = re.sub(r'/api/v\d+/', '/', fp)
        found = any(
            re.sub(r'/api/v\d+/', '/', op) == fp_simple
            for op in openapi_paths
        )
        if not found:
            unknown_paths.append(fp)

    if unknown_paths and len(unknown_paths) <= 5:
        issues.append(CheckIssue(
            severity="warning",
            category="contract_mismatch",
            message=f"前端 API 调用路径在 OpenAPI 中未定义: {unknown_paths}",
        ))

    return issues


def run_programmatic_checks(
    task_name: str,
    task: dict,
    result: str,
    workdir: str,
    manifest=None,
) -> list[CheckIssue]:
    """对单个任务运行所有程序化检查，返回问题列表"""
    issues = []
    task_description = task.get("description", "")
    design_refs = task.get("design_refs", [])

    # 1. 输出非空检查
    issues.extend(_check_output_not_empty(task_name, result))

    # 2. 文件存在性检查
    issues.extend(_check_file_existence(task_name, result, workdir))

    # 3. 源文件质量检查（非空壳）
    issues.extend(_check_source_file_quality(task_name, result, workdir))

    # 3.5 技术栈合规性检查（wrong language = critical failure）
    issues.extend(_check_tech_stack_compliance(task_name, task, result, workdir))

    # 4. Import 有效性检查（Python 项目）
    issues.extend(_check_import_validity(task_name, result, workdir))

    # 5. 任务描述覆盖率检查
    if task_description:
        issues.extend(_check_description_coverage(task_name, result, task_description))

    # 6. 设计文档覆盖率检查
    issues.extend(_check_design_doc_coverage(task_name, result, workdir, design_refs))

    # 7. 跨文件引用一致性检查（属性引用 + 方法调用）
    issues.extend(_check_cross_file_references(task_name, result, workdir))

    # 8. 基建任务专项检查
    issues.extend(_check_scaffolding_output(task_name, task, result, workdir))

    # 9. 基建任务设计文档对齐检查
    issues.extend(_check_scaffolding_design_alignment(task_name, task, result, workdir))

    # 10. 契约一致性检查（结构化校验替代旧的纯文本检查）
    if manifest:
        try:
            from app.core.contract.validator import ContractValidator, Severity
            validator = ContractValidator(manifest, workdir)
            manifest_issues = validator.validate_task_output(task_name, result)
            for mi in manifest_issues:
                severity = "critical" if mi.severity == Severity.CRITICAL else (
                    "warning" if mi.severity == Severity.WARNING else "info"
                )
                issues.append(CheckIssue(severity, mi.category.value, mi.message))
        except Exception as e:
            logger.warning(f"[Checker] 任务 {task_name} 契约校验异常: {e}")
            # Fallback 到旧的纯文本检查
            issues.extend(_check_field_consistency(task_name, result, workdir))
    else:
        issues.extend(_check_field_consistency(task_name, result, workdir))

    # 11. 敏感信息泄露检查
    issues.extend(_check_secrets_leak(task_name, result, workdir))

    # 12. TODO/FIXME 残留检查
    issues.extend(_check_todo_residual(task_name, result, workdir))

    # 13. 测试文件存在性检查（仅开发角色）
    issues.extend(_check_test_file_existence(task_name, result, workdir, task))

    # 14. 测试任务范围检查（检测测试任务是否越界创建业务代码）
    issues.extend(_check_test_task_scope(task_name, result, workdir, task))

    # 15. Lint 检查证据（仅开发角色）
    issues.extend(_check_lint_evidence(task_name, result, workdir, task))

    # 16. 安全基础设施检查（backend_senior 安全任务完成后）
    issues.extend(_check_security_basics(task_name, result, workdir, task))

    # 17. 测试基础设施检查（基建任务完成后，仅 Python 项目）
    if _detect_project_backend_type(workdir) == "python":
        issues.extend(_check_test_infrastructure(task_name, result, workdir, task))

    # 18. Makefile 存在性检查（devops 任务完成后）
    issues.extend(_check_makefile_exists(task_name, result, workdir, task))

    # 19. Alembic 迁移配置检查（仅 Python 项目）
    if _detect_project_backend_type(workdir) == "python":
        issues.extend(_check_alembic_configured(task_name, result, workdir, task))

    # 20. 结构化日志检查
    issues.extend(_check_structured_logging(task_name, result, workdir, task))

    # 21. .env 配置一致性检查（仅 Python 项目：Settings extra="ignore"、VITE_* 同步、CORS）
    if _detect_project_backend_type(workdir) == "python":
        issues.extend(_check_env_consistency(task_name, result, workdir, task))

    # 22. 构建/部署路径一致性检查（docker-compose、Makefile）
    issues.extend(_check_build_path_consistency(task_name, result, workdir, task))

    # 23. Vite 代理端口一致性检查
    issues.extend(_check_vite_proxy_port(task_name, result, workdir, task))

    # 24. .env.example 覆盖度检查
    issues.extend(_check_env_example_coverage(task_name, result, workdir, task))

    # 25. OpenAPI 路径一致性检查
    issues.extend(_check_openapi_path_consistency(task_name, result, workdir, task))

    # 26. Response Schema 一致性检查
    issues.extend(_check_response_schema_consistency(task_name, result, workdir, task))

    # 27. 前端 API 调用一致性检查
    issues.extend(_check_frontend_api_consistency(task_name, result, workdir, task))

    # 28. Java 版本 / 跨配置一致性检查
    issues.extend(_check_java_config_consistency(task_name, result, workdir, task))

    return issues


def _format_issues_for_feedback(issues: list[CheckIssue]) -> str:
    """将程序化检查的问题格式化为反馈文本"""
    if not issues:
        return ""

    lines = ["程序化检查发现以下问题："]
    for i, issue in enumerate(issues, 1):
        lines.append(f"  {i}. [{issue.severity}] {issue.message}")
    return "\n".join(lines)


def _issues_need_rerun(issues: list[CheckIssue]) -> bool:
    """判断问题是否严重到需要重新执行"""
    return any(i.severity == "critical" for i in issues)


def _parse_quality_score(review_text: str) -> dict | None:
    """从 LLM 审查结果中解析质量评分。

    期望格式：SCORE: correct=N code_quality=N security=N maintainability=N performance=N
    返回: {"overall": N, "dimensions": {"correctness": N, ...}} 或 None
    """
    import re as _re
    match = _re.search(
        r'SCORE:\s*correct=(\d+)\s+code_quality=(\d+)\s+security=(\d+)\s+maintainability=(\d+)\s+performance=(\d+)',
        review_text, _re.IGNORECASE
    )
    if not match:
        return None
    try:
        dims = {
            "correctness": int(match.group(1)),
            "code_quality": int(match.group(2)),
            "security": int(match.group(3)),
            "maintainability": int(match.group(4)),
            "performance": int(match.group(5)),
        }
        overall = sum(dims.values()) // len(dims)
        return {"overall": overall, "dimensions": dims}
    except (ValueError, IndexError):
        return None


# ── Claude Code 审查 ──────────────────────────────────────


def _parse_quality_score_from_score_text(score_text: str) -> dict | None:
    """从 SCORE: correct=N ... 格式的文本解析质量评分"""
    import re as _re
    match = _re.search(
        r'SCORE:\s*correct=(\d+)\s+code_quality=(\d+)\s+security=(\d+)\s+maintainability=(\d+)\s+performance=(\d+)',
        score_text, _re.IGNORECASE
    )
    if not match:
        return None
    try:
        dims = {
            "correctness": int(match.group(1)),
            "code_quality": int(match.group(2)),
            "security": int(match.group(3)),
            "maintainability": int(match.group(4)),
            "performance": int(match.group(5)),
        }
        overall = sum(dims.values()) // len(dims)
        return {"overall": overall, "dimensions": dims}
    except (ValueError, IndexError):
        return None


# ── LLM 审查 ──────────────────────────────────────────────────


async def _check_single_task(task, results, iteration_count, company_id, token_tracker, profiler, workdir: str, manifest=None, cancelled_tasks: set[str] | None = None):
    """审查单个任务，返回 (task_name, action, review_text, issues, quality_score, lint_data)
    action: 'pass' | 'fail' | 'skip'
    lint_data: {"tool": str, "summary": str, "issues": list} | None
    """
    task_name = task["name"]
    result = results.get(task_name, "")

    # 检查任务是否已取消（使用预获取的集合，避免并发 DB 访问）
    if cancelled_tasks and task_name in cancelled_tasks:
        return (task_name, "skip", "", [], None, None)

    # ── Phase 1: 程序化检查（快速，确定性）──
    prog_issues = run_programmatic_checks(task_name, task, result, workdir, manifest=manifest)

    # 解析 lint 输出（结构化存储）
    lint_data = _parse_lint_output(result)

    # 测试任务结果解析：提取通过/失败统计
    _role_key = task.get("role_key", "")
    if _role_key in ("test_writer", "integration_tester") and result:
        # 尝试匹配 "通过 X / 失败 Y / 总计 Z" 格式
        test_stats = re.search(r'通过\s*(\d+)\s*/\s*失败\s*(\d+)\s*/\s*总计\s*(\d+)', result)
        if not test_stats:
            # 备选格式: "通过: X, 失败: Y" 或 "通过 X, 失败 Y"
            test_stats = re.search(r'通过[:\s]*(\d+).*?失败[:\s]*(\d+)', result)
        if test_stats:
            passed = int(test_stats.group(1))
            failed = int(test_stats.group(2))
            _is_integration = _role_key == "integration_tester"

            if _is_integration:
                # 集成测试：提取 Bug 描述
                bug_descriptions = re.findall(r'BUG-\d+[:\s]*(.+?)(?=\n|$)', result)
                bug_summary = "\n".join(f"- {b.strip()}" for b in bug_descriptions[:10]) if bug_descriptions else ""
                _category = "integration_test_failure"
            else:
                # 单测：提取失败测试名称
                failed_test_names = re.findall(r'FAILED\s+(\S+)', result)
                bug_summary = f"失败测试: {', '.join(failed_test_names[:10])}" if failed_test_names else ""
                _category = "test_partial_failure"

            if failed > 0 and passed == 0:
                logger.warning(f"[CHECKER] {task_name}: {'集成' if _is_integration else ''}测试全部失败 ({failed})")
                _label = "集成测试" if _is_integration else "测试"
                return (task_name, "fail",
                    f"{_label}全部失败 ({failed} 个问题)，请检查代码。\n{bug_summary}",
                    prog_issues, None, lint_data)
            elif failed > 0:
                _label = "集成测试" if _is_integration else "测试"
                prog_issues.append(CheckIssue("warning", _category,
                    f"{_label}发现 {failed} 个问题 (通过 {passed})。\n{bug_summary}"))
                logger.info(f"[CHECKER] {task_name}: {_label}发现 {failed} 个问题 (通过 {passed})")

    # 记录到日志
    if prog_issues:
        for issue in prog_issues:
            log_fn = logger.warning if issue.severity in ("critical", "warning") else logger.info
            log_fn(f"[CHECKER] {task_name}: {issue}")

    # 纯模拟模式跳过 LLM 审查
    if "[模拟]" in result:
        if _issues_need_rerun(prog_issues):
            return (task_name, "fail", _format_issues_for_feedback(prog_issues), prog_issues, None, lint_data)
        return (task_name, "pass", "", prog_issues, None, lint_data)

    # 如果程序化检查发现 critical 问题，直接 FAIL
    if _issues_need_rerun(prog_issues):
        return (task_name, "fail", _format_issues_for_feedback(prog_issues), prog_issues, None, lint_data)

    # ── Phase 2: Claude Code 审查 ──
    written_files = _extract_written_files(result)

    if not written_files or not workdir:
        # 无文件产出，仅依赖程序化检查
        return (task_name, "pass", "", prog_issues, None, lint_data)

    # 跳过 LLM 审查：只有单文件且无任何 warning 且非测试任务时跳过
    has_warnings = any(i.severity == "warning" for i in prog_issues)
    is_test_task = task.get("role_key") in ("test_writer", "integration_tester")
    if len(written_files) <= 1 and not has_warnings and not is_test_task:
        logger.info(f"[CHECKER] {task_name}: 跳过 LLM 审查（{len(written_files)} 个文件，无 warning）")
        return (task_name, "pass", "", prog_issues, None, lint_data)

    # 跳过条件：已迭代 2+ 次时不再 LLM 审查（避免无限循环）
    if iteration_count >= 2:
        logger.info(f"[CHECKER] {task_name}: 跳过 LLM 审查（已迭代 {iteration_count + 1} 次）")
        return (task_name, "pass", "", prog_issues, None, lint_data)

    try:
        from app.core.claude_runner import run_claude_review

        prog_hint = ""
        if any(i.severity == "warning" for i in prog_issues):
            warnings = [i.message for i in prog_issues if i.severity == "warning"]
            prog_hint = "\n".join(f"- {w}" for w in warnings[:3])

        design_refs = task.get("design_refs", [])

        review_result = await run_claude_review(
            task_name=task_name,
            task_desc=task.get("description", ""),
            file_paths=written_files[:8],
            workdir=workdir,
            prog_hint=prog_hint,
            design_refs=design_refs,
            max_turns=8,
        )

        quality_score = _parse_quality_score_from_score_text(review_result["score_text"])

        if review_result["verdict"] == "fail":
            # 构建兼容格式的 FAIL 文本
            issue_lines = "\n".join(f"{i+1}. {iss}" for i, iss in enumerate(review_result["issues"][:5]))
            review_text = f"FAIL\n{issue_lines}"
            if review_result["score_text"]:
                review_text += f"\n{review_result['score_text']}"
            return (task_name, "fail", review_text, prog_issues, quality_score, lint_data)

        # PASS
        review_text = f"PASS"
        if review_result["score_text"]:
            review_text += f"\n{review_result['score_text']}"
        return (task_name, "pass", review_text, prog_issues, quality_score, lint_data)

    except Exception as e:
        logger.error(f"[CHECKER] Claude Code 审查异常 {task_name}: {e}")
        if _issues_need_rerun(prog_issues):
            return (task_name, "fail", _format_issues_for_feedback(prog_issues), prog_issues, None, lint_data)
        return (task_name, "pass", "", prog_issues, None, lint_data)


# ── 主节点 ──────────────────────────────────────────────────


async def checker_node(state: CompanyState) -> CompanyState:
    """
    制作者-检查者模式：程序化静态检查 + LLM 深度审查
    - 只审查本轮新增完成的任务（_just_executed_tasks）
    - Phase 1: 程序化检查（文件存在性、空壳检测、import 有效性、描述覆盖率）
    - Phase 2: LLM 审查（读取实际文件内容，检查功能完整性和代码质量）
    - 并行审查所有需要检查的任务
    """
    results = dict(state.get("results", {}))
    errors = dict(state.get("errors", {}))
    tasks = state.get("tasks", [])
    iteration_count = state.get("iteration_count", 0)
    db = state.get("_db")
    workdir = state.get("workdir", "")

    # 设置工作目录沙箱
    set_workdir(workdir)

    # Token 追踪
    token_tracker = state.get("_token_tracker")
    profiler = state.get("_profiler")

    # 只审查本轮执行的任务，跳过已审查通过的
    just_executed = set(state.get("_just_executed_tasks", []))

    # 收集需要审查的任务
    tasks_to_check = []
    for task in tasks:
        task_name = task["name"]
        if task_name not in results:
            continue
        if task_name not in just_executed:
            continue
        tasks_to_check.append(task)

    # 并行审查
    if tasks_to_check:
        company_id = state.get("company_id", "")
        manifest_obj = state.get("_manifest")

        # 顺序预检：在主 DB 会话中检查取消状态（asyncpg 不支持同连接并发操作）
        cancelled_tasks: set[str] = set()
        if db and company_id:
            try:
                from sqlalchemy import select
                from app.models.task import Task
                db_result = await db.execute(
                    select(Task.name, Task.status).where(
                        Task.company_id == int(company_id),
                        Task.name.in_([t["name"] for t in tasks_to_check]),
                    )
                )
                for name, status in db_result.fetchall():
                    if status == "cancelled":
                        cancelled_tasks.add(name)
            except Exception:
                pass

        check_results = await asyncio.gather(*[
            _check_single_task(task, results, iteration_count, company_id, token_tracker, profiler, workdir, manifest=manifest_obj, cancelled_tasks=cancelled_tasks)
            for task in tasks_to_check
        ])

        all_issues = []
        bug_tasks_to_create = []  # 统一收集：FAIL@max_iteration 转化 + PASS 有 warning
        lint_writes = {}  # {task_name: lint_data} — 结构化 lint 结果
        for task_name, action, review, issues, quality_score, lint_data in check_results:
            # 收集 lint 数据
            if lint_data:
                lint_writes[task_name] = lint_data
            all_issues.extend(issues)
            if action == "skip":
                results.pop(task_name, None)
            elif action == "fail":
                critical_issues = [i for i in issues if i.severity == "critical"]
                # 只有 critical 问题才重试（最多 2 轮），warning 直接放行并创建 bug_fix
                if iteration_count < 2 and critical_issues:
                    # 合并程序化检查反馈和 LLM 反馈
                    feedback_parts = []
                    if review and "FAIL" in review:
                        feedback_parts.append(review)
                    if issues:
                        prog_feedback = _format_issues_for_feedback(issues)
                        if prog_feedback and prog_feedback not in review:
                            feedback_parts.append(prog_feedback)
                    combined_feedback = "\n\n".join(feedback_parts) if feedback_parts else review

                    errors[task_name] = f"检查未通过 (第{iteration_count + 1}轮): {combined_feedback}"
                    results.pop(task_name, None)

                    # 重置 DB 中任务状态为 pending，否则 executor 会跳过"已完成"的任务
                    if db and company_id:
                        try:
                            from sqlalchemy import select
                            from app.models.task import Task
                            db_result = await db.execute(
                                select(Task).where(Task.company_id == int(company_id), Task.name == task_name)
                            )
                            db_task = db_result.scalar_one_or_none()
                            if db_task and db_task.status == "done":
                                db_task.status = "pending"
                                db_task.feedback = combined_feedback
                                db_task.result = None
                                db_task.iteration_count = (db_task.iteration_count or 0) + 1
                                await db.commit()
                                logger.info(f"[CHECKER] 已重置任务 '{task_name}' 状态为 pending 以重新执行 (迭代 {db_task.iteration_count})")
                        except Exception as e:
                            logger.warning(f"[CHECKER] 重置任务 '{task_name}' 状态失败: {e}")
                else:
                    # 非 critical 问题或已达重试上限：创建 bug_fix 任务但不重试原任务
                    fixable_issues = [
                        i for i in issues
                        if i.severity in ("critical", "warning") and i.category not in ("design_coverage",)
                    ]
                    if fixable_issues and not task_name.startswith("[Bug修复]"):
                        current_task = next((t for t in tasks if t["name"] == task_name), None)
                        if current_task and current_task.get("role_key") == "integration_tester":
                            for issue in fixable_issues:
                                responsible_task = _find_bug_responsible_task(issue.message, tasks)
                                if responsible_task and not responsible_task["name"].startswith("[Bug修复]"):
                                    bug_tasks_to_create.append((responsible_task["name"], responsible_task, [issue]))
                                    logger.info(f"[CHECKER] 集成测试 '{task_name}' 发现 bug，为 '{responsible_task['name']}' 创建 Bug 修复任务")
                        elif current_task and current_task.get("role_key") == "test_writer":
                            parent_task = _find_test_parent_task(current_task, tasks)
                            if parent_task and not parent_task["name"].startswith("[Bug修复]"):
                                test_feedback = review if review else "测试任务反复执行失败"
                                test_issue = CheckIssue("critical", "test_failure",
                                    f"测试任务「{task_name}」反复失败，代码存在 bug。\n{test_feedback}")
                                bug_tasks_to_create.append((parent_task["name"], parent_task, [test_issue]))
                                logger.info(f"[CHECKER] test_writer 任务 '{task_name}' 有问题，为原始任务 '{parent_task['name']}' 创建 Bug 修复任务")
                        elif current_task:
                            bug_tasks_to_create.append((task_name, current_task, fixable_issues))
                            logger.info(f"[CHECKER] 任务 '{task_name}' 有 {len(fixable_issues)} 个非致命问题，创建 Bug 修复任务（原任务标记完成）")

        # 跨任务文件冲突检测（程序化，不需要 LLM 调用）
        # 统一写入质量评分（避免并发 db.commit）
        quality_writes = {r[0]: r[4] for r in check_results if r[4] is not None}
        if quality_writes and db and company_id:
            try:
                from sqlalchemy import select
                from app.models.task import Task
                for q_task_name, q_score in quality_writes.items():
                    db_result = await db.execute(
                        select(Task).where(Task.company_id == int(company_id), Task.name == q_task_name)
                    )
                    db_task = db_result.scalar_one_or_none()
                    if db_task:
                        db_task.quality_score = q_score
                await db.commit()
            except Exception as e:
                logger.warning(f"[CHECKER] 批量写入质量评分失败: {e}")
                try:
                    await db.rollback()
                except Exception:
                    pass

        # 写入结构化 lint 结果到 DB
        if lint_writes and db and company_id:
            try:
                from sqlalchemy import select
                from app.models.task import Task
                for l_task_name, l_data in lint_writes.items():
                    db_result = await db.execute(
                        select(Task).where(Task.company_id == int(company_id), Task.name == l_task_name)
                    )
                    db_task = db_result.scalar_one_or_none()
                    if db_task:
                        db_task.lint_issues = l_data
                await db.commit()
                logger.info(f"[CHECKER] 已写入 {len(lint_writes)} 个任务的 lint 结构化数据")
            except Exception as e:
                logger.warning(f"[CHECKER] 写入 lint 数据失败: {e}")
                try:
                    await db.rollback()
                except Exception:
                    pass

        # Bug 任务自动创建：对 pass 但有 warning 级别问题的任务创建 bug_fix 子任务
        # 不对 bug_fix 类型任务再创建 bug_fix（防止无限循环）
        # （bug_tasks_to_create 已在上方 FAIL 路径中初始化，此处继续追加）
        for task_name, action, review, issues, quality_score, lint_data in check_results:
            if task_name.startswith("[Bug修复]"):
                continue
            if action != "pass" or not issues:
                continue

            current_task = next((t for t in tasks if t["name"] == task_name), None)

            # integration_tester 发现 bug → 按文件路径/关键词路由到对应 dev 任务
            if current_task and current_task.get("role_key") == "integration_tester":
                test_failures = [i for i in issues if i.category == "integration_test_failure"]
                for failure in test_failures:
                    responsible_task = _find_bug_responsible_task(failure.message, tasks)
                    if responsible_task and not responsible_task["name"].startswith("[Bug修复]"):
                        bug_tasks_to_create.append((responsible_task["name"], responsible_task, [failure]))
                        logger.info(f"[CHECKER] 集成测试 '{task_name}' 发现 bug，为 '{responsible_task['name']}' 创建 Bug 修复任务")
                continue

            # test_writer 部分失败 → bug_fix 创建给原始 dev 任务
            if current_task and current_task.get("role_key") == "test_writer":
                test_failures = [i for i in issues if i.category == "test_partial_failure"]
                if test_failures:
                    parent_task = _find_test_parent_task(current_task, tasks)
                    if parent_task and not parent_task["name"].startswith("[Bug修复]"):
                        bug_tasks_to_create.append((parent_task["name"], parent_task, test_failures))
                        logger.info(f"[CHECKER] test_writer 任务 '{task_name}' 测试部分失败，为原始开发任务 '{parent_task['name']}' 创建 Bug 修复任务")
                continue

            # 非 test_writer 任务：原有逻辑
            major_issues = [
                i for i in issues
                if i.severity == "warning" and i.category not in ("design_coverage",)
            ]
            if major_issues and current_task:
                bug_tasks_to_create.append((task_name, current_task, major_issues))

        if bug_tasks_to_create and db and company_id:
            try:
                from sqlalchemy import select as sa_select
                from app.services.task_service import create_bug_task
                from app.models.task import Task as TaskModel
                created_count = 0
                for parent_name, parent_task, findings in bug_tasks_to_create:
                    bug_task = await create_bug_task(
                        db, int(company_id), parent_name, parent_task, findings
                    )
                    if bug_task:
                        created_count += 1
                        # 注入到 state 的任务列表和依赖图中，让 dispatcher 能拾取
                        state_tasks = state.get("tasks", [])
                        state_tasks.append({
                            "name": bug_task.name,
                            "role_key": bug_task.role_key,
                            "depends_on": [parent_name],
                            "description": bug_task.description or "",
                            "design_refs": parent_task.get("design_refs", []),
                            "_is_bug_fix": True,
                        })
                        state["tasks"] = state_tasks
                        dep_graph = state.get("dependency_graph", {})
                        dep_graph[bug_task.name] = [parent_name]
                        state["dependency_graph"] = dep_graph

                        # 写 open_findings 到父任务
                        db_result = await db.execute(
                            sa_select(TaskModel).where(
                                TaskModel.company_id == int(company_id),
                                TaskModel.name == parent_name,
                            )
                        )
                        parent_db_task = db_result.scalar_one_or_none()
                        if parent_db_task:
                            parent_db_task.open_findings = [
                                {"severity": i.severity, "category": i.category, "message": i.message}
                                for i in findings
                            ]

                        # 集成测试 Bug → 同时注入复测任务（bug_fix 完成后重新验证）
                        # 限制最多 2 个复测任务防止无限循环
                        if parent_task.get("role_key") == "integration_tester" or parent_task.get("_is_integration_test"):
                            existing_retest = sum(
                                1 for t in state_tasks
                                if t.get("name", "").startswith("[复测]")
                            )
                            if existing_retest < 2:
                                findings_text = "\n".join(
                                    f"- [{i.severity}] {i.message}" for i in findings
                                )
                                retest_task = {
                                    "name": f"[复测] {bug_task.name}",
                                    "role_key": "integration_tester",
                                    "depends_on": [bug_task.name],
                                    "description": (
                                        f"Bug 修复后的回归测试。重新验证以下修复的问题：\n\n"
                                        f"{findings_text}\n\n"
                                        f"请重新启动服务，执行之前失败的测试场景，确认 bug 已修复。\n"
                                        f"如果发现新问题或修复不完整，在测试报告中说明。"
                                    ),
                                    "design_refs": parent_task.get("design_refs", []),
                                    "_is_test": True,
                                    "_is_integration_test": True,
                                    "_is_retest": True,
                                }
                                state_tasks.append(retest_task)
                                dep_graph[retest_task["name"]] = [bug_task.name]
                                state["tasks"] = state_tasks
                                state["dependency_graph"] = dep_graph
                                logger.info(f"[CHECKER] 创建复测任务 '{retest_task['name']}'，依赖 '{bug_task.name}'")
                await db.commit()
                if created_count:
                    logger.info(f"[CHECKER] 自动创建 {created_count} 个 Bug 修复任务")
            except Exception as e:
                logger.warning(f"[CHECKER] Bug 任务创建失败: {e}")
                try:
                    await db.rollback()
                except Exception:
                    pass

        # 跨任务文件冲突检测（程序化，不需要 LLM 调用）
        if len(just_executed) > 1 and iteration_count < 3:
            _detect_file_conflicts(just_executed, results, errors, iteration_count)

        # 输出本轮检查统计
        criticals = sum(1 for i in all_issues if i.severity == "critical")
        warnings = sum(1 for i in all_issues if i.severity == "warning")
        infos = sum(1 for i in all_issues if i.severity == "info")
        logger.info(f"[CHECKER] 第{iteration_count + 1}轮审查完成: "
                     f"{len(tasks_to_check)} 个任务, "
                     f"程序化检查: {criticals} critical, {warnings} warning, {infos} info")

    state["results"] = results
    state["errors"] = errors
    state["iteration_count"] = iteration_count + 1
    state["updated_at"] = __import__("datetime").datetime.now().isoformat()
    return state


def _detect_file_conflicts(just_executed, results, errors, iteration_count):
    """跨任务文件冲突检测：检查本轮完成的任务是否写入了相同文件。

    调度阶段已通过 target_files 做了主动防护，此处仅做兜底告警。
    发现冲突时只记录 warning，不 fail 任务（避免浪费已执行的任务产出）。
    """
    # 从每个任务结果中提取文件路径
    file_to_task = {}
    conflict_count = 0
    for task_name in just_executed:
        result = results.get(task_name, "")
        if not result:
            continue
        all_paths = set(_extract_written_files(result))
        for p in all_paths:
            if not p:
                continue
            if p in file_to_task:
                prev_task, _ = file_to_task[p]
                conflict_count += 1
                logger.warning(
                    f"[CHECKER] 文件冲突（已告警）: {p} 同时被 [{prev_task}] 和 [{task_name}] 操作。"
                    f"调度阶段应已通过 target_files 串行化，此处为兜底检测。"
                )
            else:
                file_to_task[p] = (task_name, "")

    if conflict_count:
        logger.info(f"[CHECKER] 跨任务文件冲突检测: 发现 {conflict_count} 处冲突（已记录告警）")
