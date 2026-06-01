"""代码关系图谱 — 扫描产出项目代码，构建字段/符号级关联关系。

在 executor 执行任务时，查询图谱获取被修改文件的关联信息，
注入 LLM 上下文，让智能体做"整体感知"的修改。
"""
import json
import logging
import os
import re
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

# 支持的源文件扩展名
_SCANNABLE_EXTENSIONS = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".vue",
    ".go", ".java", ".rs", ".rb", ".php", ".cs", ".kt", ".swift",
    ".scala", ".ex", ".exs", ".c", ".cpp", ".h", ".hpp",
    ".md",  # contract.md 等设计文档
}

# 配置/环境文件（不需要扩展名匹配，按文件名识别）
_CONFIG_FILENAMES = {
    ".env", ".env.local", ".env.development", ".env.production", ".env.example",
    ".env.staging", ".env.test", ".env.docker",
    "docker-compose.yml", "docker-compose.yaml", "docker-compose.override.yml",
    "Dockerfile", "Dockerfile.dev", "Dockerfile.prod",
    "nginx.conf", "nginx.default.conf",
    "application.yml", "application.yaml", "application.properties",
    "application-dev.yml", "application-prod.yml",
    "config.yml", "config.yaml", "config.toml", "config.json",
    "settings.py", "settings.local.py", "conf.py",
    ".sequelizerc", ".prettierrc", ".eslintrc", ".babelrc", "tsconfig.json",
    "vite.config.ts", "vite.config.js",
    "next.config.js", "next.config.mjs", "next.config.ts",
    "nuxt.config.ts", "angular.json",
    "Makefile", "Taskfile.yml",
}

# 不需要扫描的目录
_SKIP_DIRS = {
    "node_modules", ".git", "__pycache__", "venv", ".venv",
    "dist", "build", ".next", ".nuxt", ".output", "target",
    ".idea", ".vscode", "coverage", ".gradle", ".mvn",
    "bin", "obj", "vendor", "Pods", ".pytest_cache", ".mypy_cache", ".cache",
    "migrations",
}


@dataclass
class FileRelation:
    """两个文件之间的关联关系"""
    file_path: str
    relation_types: list[str] = field(default_factory=list)   # ["import", "field_share", "api_call"]
    shared_symbols: list[str] = field(default_factory=list)   # 共享的字段/函数/类名


@dataclass
class FileMeta:
    """文件的元信息"""
    file_path: str
    file_type: str = ""         # "python", "typescript", "java", "go", "markdown"
    imports: list[str] = field(default_factory=list)    # import 的模块路径
    exports: list[str] = field(default_factory=list)    # 导出的类/函数/变量名
    fields: list[str] = field(default_factory=list)     # 字段名（Column、interface 字段、类属性等）
    functions: list[str] = field(default_factory=list)  # 函数/方法名
    classes: list[str] = field(default_factory=list)    # 类/接口/结构体名
    routes: list[str] = field(default_factory=list)     # API 路由路径
    api_calls: list[str] = field(default_factory=list)  # API 调用路径（前端发请求）


class CodeRelationGraph:
    """轻量级代码关系图谱，基于文件扫描构建"""

    def __init__(self):
        # 邻接表: file_path → {related_file_path: FileRelation}
        self.relations: dict[str, dict[str, FileRelation]] = {}
        # 文件元信息: file_path → FileMeta
        self.file_meta: dict[str, FileMeta] = {}
        # contract.md 中的字段定义: table_name → [field_names]
        self.contract_fields: dict[str, list[str]] = {}

    def build_or_load(self, workdir: str) -> None:
        """构建或从缓存加载图谱"""
        cache_path = os.path.join(workdir, ".code_graph_cache.json")
        try:
            if self._try_load_cache(cache_path, workdir):
                logger.info(f"[代码图谱] 缓存加载成功: {cache_path}")
                return
        except Exception as e:
            logger.info(f"[代码图谱] 缓存加载失败: {e}")

        # 缓存未命中 → 构建图谱
        logger.info(f"[代码图谱] 缓存未命中，开始构建图谱 (workdir={workdir})")
        self.build(workdir)
        logger.info(f"[代码图谱] 图谱构建完成: {len(self.file_meta)} 个文件, {sum(len(v) for v in self.relations.values())} 条关联")
        try:
            self._save_cache(cache_path)
        except Exception as e:
            logger.info(f"[代码图谱] 缓存保存失败: {e}")

    def build(self, workdir: str) -> None:
        """扫描 workdir 下所有源文件，构建关系图谱"""
        self.relations.clear()
        self.file_meta.clear()
        self.contract_fields.clear()

        # 1. 扫描所有文件，提取元信息
        source_files = self._collect_source_files(workdir)
        for rel_path, abs_path in source_files:
            try:
                meta = self._scan_file(rel_path, abs_path)
                self.file_meta[rel_path] = meta
            except Exception as e:
                logger.info(f"[代码图谱] 扫描文件失败 {rel_path}: {e}")

        # 2. 提取 contract.md 字段
        for rel_path, meta in self.file_meta.items():
            if rel_path.endswith("contract.md") or "contract" in rel_path.lower():
                self._extract_contract_fields(rel_path, meta)

        # 3. 建立 import 关联
        self._build_import_relations(workdir)

        # 4. 建立符号共享关联
        self._build_symbol_share_relations()

        # 5. 建立 API 路由关联（后端路由 ↔ 前端调用）
        self._build_api_route_relations()

        # 6. 建立 contract 字段关联
        self._build_contract_field_relations()

        # 7. 建立配置文件关联（代码中的字段名 ↔ .env/config 中的键名）
        self._build_config_relations()

    def get_impact_summary(self, target_files: list[str]) -> str:
        """生成影响分析文本，注入 LLM prompt"""
        if not target_files:
            return ""

        lines = ["【代码关联分析 - 修改影响范围】"]
        lines.append(f"本次任务可能修改: {', '.join(target_files[:5])}")

        # 收集所有直接关联文件
        all_related: dict[str, FileRelation] = {}
        for tf in target_files:
            for rel_path, relation in self.relations.get(tf, {}).items():
                if rel_path not in all_related:
                    all_related[rel_path] = relation
                else:
                    # 合并 relation_types 和 shared_symbols
                    existing = all_related[rel_path]
                    for rt in relation.relation_types:
                        if rt not in existing.relation_types:
                            existing.relation_types.append(rt)
                    for sym in relation.shared_symbols:
                        if sym not in existing.shared_symbols:
                            existing.shared_symbols.append(sym)

        if not all_related:
            return ""

        # 按关联类型分组输出
        import_related = {k: v for k, v in all_related.items() if "import" in v.relation_types}
        symbol_related = {k: v for k, v in all_related.items() if v.shared_symbols}
        api_related = {k: v for k, v in all_related.items() if "api_call" in v.relation_types}
        contract_related = {k: v for k, v in all_related.items() if "contract_field" in v.relation_types}
        config_related = {k: v for k, v in all_related.items() if "config_key" in v.relation_types}

        # 直接关联文件（import）
        if import_related:
            lines.append("\n直接关联文件（import 关系）:")
            for rel_path, rel in import_related.items():
                meta = self.file_meta.get(rel_path)
                exports = meta.exports if meta else []
                exports_str = ", ".join(exports[:5]) if exports else ""
                detail = f" (export: {exports_str})" if exports_str else ""
                lines.append(f"  - {rel_path}{detail}")

        # 符号共享
        if symbol_related:
            lines.append("\n符号共享（字段名同时出现）:")
            for rel_path, rel in symbol_related.items():
                for sym in rel.shared_symbols[:3]:
                    lines.append(f'  - "{sym}" — 同时在: {", ".join([rel_path] + [tf for tf in target_files if sym in str(self.file_meta.get(tf, FileMeta(file_path=tf))).__class__.__name__])}')
            # 简化：列出共享符号和涉及的文件
            shared_map: dict[str, list[str]] = {}
            for tf in target_files:
                tf_meta = self.file_meta.get(tf)
                if not tf_meta:
                    continue
                all_symbols = set(tf_meta.fields + tf_meta.classes + tf_meta.functions + tf_meta.exports)
                for sym in all_symbols:
                    if sym not in shared_map:
                        shared_map[sym] = []
                    shared_map[sym].append(tf)
            for rel_path, rel in symbol_related.items():
                rel_meta = self.file_meta.get(rel_path)
                if not rel_meta:
                    continue
                rel_symbols = set(rel_meta.fields + rel_meta.classes + rel_meta.functions + rel_meta.exports)
                for sym in rel_symbols:
                    if sym in shared_map:
                        shared_map[sym].append(rel_path)

            # 去重重新输出
            lines_clean = []
            seen_syms = set()
            for sym, files in shared_map.items():
                if len(files) >= 2 and sym not in seen_syms:
                    lines_clean.append(f'  - "{sym}" — 同时在: {", ".join(files[:4])}')
                    seen_syms.add(sym)
            if lines_clean:
                lines.append("\n符号共享（字段名同时出现）:")
                lines.extend(lines_clean[:8])

        # API 路由关联
        if api_related:
            lines.append("\nAPI 路由关联（前后端）:")
            for rel_path, rel in api_related.items():
                routes = rel.shared_symbols  # 复用 shared_symbols 存路由路径
                if routes:
                    lines.append(f"  - {rel_path} (API: {', '.join(routes[:3])})")

        # 契约字段
        if self.contract_fields:
            lines.append("\n契约字段（来自 contract.md，修改需同步）:")
            for table, fields in self.contract_fields.items():
                # 只列出与目标文件相关的字段
                target_symbols = set()
                for tf in target_files:
                    tf_meta = self.file_meta.get(tf)
                    if tf_meta:
                        target_symbols.update(tf_meta.fields + tf_meta.classes)
                matching = [f"{table}.{f}" for f in fields if f in target_symbols]
                if matching:
                    lines.append(f"  - {', '.join(matching[:6])}")
                elif len(list(self.contract_fields.values())) <= 3:
                    # 契约字段不多，全部列出
                    lines.append(f"  - {', '.join(f'{table}.{f}' for f in fields[:8])}")

        # 配置文件关联
        if config_related:
            lines.append("\n配置/环境文件（可能需要同步修改）:")
            for rel_path, rel in config_related.items():
                keys = [s for s in rel.shared_symbols if not s.startswith("alias_") and not s.startswith("proxy_")]
                if keys:
                    lines.append(f"  - {rel_path} (配置键: {', '.join(keys[:5])})")
                else:
                    lines.append(f"  - {rel_path}")

        lines.append("\n注意：如果修改了字段名或类型，必须同步更新所有关联文件中的对应引用。")

        return "\n".join(lines)

    # ── 文件收集 ──

    def _collect_source_files(self, workdir: str) -> list[tuple[str, str]]:
        """收集所有需要扫描的源文件"""
        result = []
        try:
            for root, dirs, files in os.walk(workdir):
                dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".")]
                for fname in files:
                    # 跳过 .code_graph_cache.json 自身和大型生成文件
                    if fname == ".code_graph_cache.json":
                        continue
                    if fname.endswith(".lock") or fname.endswith(".min.js") or fname.endswith(".min.css"):
                        continue
                    # 跳过敏感文件内容（.env 只提取键名不提取值，但 .env 本身可能有密码等）
                    # .env.example 是安全的模板文件，可以扫描
                    if fname == ".env" or fname == ".env.local":
                        continue  # 跳过真实 .env（可能有敏感值），只扫描 .env.example
                    ext = os.path.splitext(fname)[1].lower()
                    if ext in _SCANNABLE_EXTENSIONS or fname in _CONFIG_FILENAMES:
                        abs_path = os.path.join(root, fname)
                        rel_path = os.path.relpath(abs_path, workdir).replace("\\", "/")
                        result.append((rel_path, abs_path))
        except Exception as e:
            logger.info(f"[代码图谱] 文件收集失败: {e}")
        return result

    # ── 分派扫描器 ──

    def _scan_file(self, rel_path: str, abs_path: str) -> FileMeta:
        """根据文件类型分派到对应的扫描器"""
        fname = os.path.basename(rel_path)
        ext = os.path.splitext(rel_path)[1].lower()

        # 配置/环境文件 → 专用扫描器
        if fname in _CONFIG_FILENAMES:
            return self._scan_config_file(rel_path, abs_path)

        if ext == ".py":
            return self._scan_python(rel_path, abs_path)
        elif ext in (".ts", ".tsx", ".js", ".jsx"):
            return self._scan_typescript(rel_path, abs_path)
        elif ext == ".vue":
            return self._scan_vue(rel_path, abs_path)
        elif ext == ".java":
            return self._scan_java(rel_path, abs_path)
        elif ext == ".go":
            return self._scan_go(rel_path, abs_path)
        elif ext in (".rs",):
            return self._scan_rust(rel_path, abs_path)
        elif ext in (".md",):
            return self._scan_markdown(rel_path, abs_path)
        else:
            return self._generic_scan(rel_path, abs_path)

    # ── Python 扫描器 ──

    def _scan_python(self, rel_path: str, abs_path: str) -> FileMeta:
        meta = FileMeta(file_path=rel_path, file_type="python")
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except OSError:
            return meta

        # imports
        meta.imports = re.findall(r'^(?:from|import)\s+(\S+)', content, re.MULTILINE)
        # exports (class, function, variable)
        meta.classes = re.findall(r'^class\s+(\w+)', content, re.MULTILINE)
        meta.functions = re.findall(r'^(?:async\s+)?def\s+(\w+)', content, re.MULTILINE)
        meta.exports = meta.classes + meta.functions
        # fields (Column, class attributes)
        meta.fields = re.findall(r'Column\(["\'](\w+)["\']', content)
        meta.fields.extend(re.findall(r'(\w+)\s*=\s*(?:Column|mapped_column|Field)', content))
        # routes (FastAPI, Flask)
        meta.routes = re.findall(r'@(?:router|app)\.(?:get|post|put|delete|patch)\(["\']([^"\']+)["\']', content)
        # api calls (requests, httpx)
        meta.api_calls = re.findall(r'(?:requests|httpx|aiohttp)\.(?:get|post|put|delete)\(["\']([^"\']+)["\']', content)

        return meta

    # ── TypeScript/JavaScript 扫描器 ──

    def _scan_typescript(self, rel_path: str, abs_path: str) -> FileMeta:
        meta = FileMeta(file_path=rel_path, file_type="typescript")
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except OSError:
            return meta

        # imports
        meta.imports = re.findall(r"""import\s+.*?from\s+['"]([^'"]+)['"]""", content)
        # exports
        meta.classes = re.findall(r'(?:export\s+)?(?:class|interface|type|enum)\s+(\w+)', content)
        meta.functions = re.findall(r'(?:export\s+)?(?:async\s+)?function\s+(\w+)', content)
        # interface fields
        interface_blocks = re.findall(r'(?:interface|type)\s+\w+\s*(?:=\s*)?\{([^}]+)\}', content)
        for block in interface_blocks:
            fields = re.findall(r'(?:readonly\s+)?(\w+)(?:\?)?\s*[=:]', block)
            meta.fields.extend(fields)
        # routes (express, nestjs)
        meta.routes = re.findall(r'\.(?:get|post|put|delete|patch)\s*\(\s*["\']([^"\']+)["\']', content)
        # api calls (axios, fetch)
        meta.api_calls = re.findall(r'(?:axios|fetch|request)\.(?:get|post|put|delete|patch)\s*\(\s*["\']([^"\']+)["\']', content)
        meta.api_calls.extend(re.findall(r"""(?:axios|request)\.(?:get|post|put|delete)\s*\(\s*['"]([^'"]+)['"]""", content))
        # also catch template literal api calls
        meta.api_calls.extend(re.findall(r'`(/api/[^`]+)`', content))

        meta.exports = meta.classes + meta.functions

        return meta

    # ── Vue 扫描器 ──

    def _scan_vue(self, rel_path: str, abs_path: str) -> FileMeta:
        meta = FileMeta(file_path=rel_path, file_type="vue")
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except OSError:
            return meta

        # 提取 <script> 块内容
        script_match = re.search(r'<script[^>]*>(.*?)</script>', content, re.DOTALL)
        script_content = script_match.group(1) if script_match else content

        # imports
        meta.imports = re.findall(r"""import\s+.*?from\s+['"]([^'"]+)['"]""", script_content)
        # components and composables
        meta.classes = re.findall(r'(?:interface|type)\s+(\w+)', script_content)
        meta.functions = re.findall(r'(?:export\s+)?(?:async\s+)?function\s+(\w+)', script_content)
        meta.functions.extend(re.findall(r'const\s+(use\w+)\s*=', script_content))  # composables
        # api calls
        meta.api_calls = re.findall(r"""(?:axios|request|api)\.(?:get|post|put|delete|patch)\s*\(\s*['"]([^'"]+)['"]""", script_content)
        meta.api_calls.extend(re.findall(r'`(/api/[^`]+)`', script_content))

        meta.exports = meta.classes + meta.functions

        return meta

    # ── Java 扫描器 ──

    def _scan_java(self, rel_path: str, abs_path: str) -> FileMeta:
        meta = FileMeta(file_path=rel_path, file_type="java")
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except OSError:
            return meta

        # imports
        meta.imports = re.findall(r'^import\s+(\S+);', content, re.MULTILINE)
        # classes, interfaces, enums
        meta.classes = re.findall(r'(?:public|private|protected)?\s*(?:abstract\s+)?(?:class|interface|enum)\s+(\w+)', content)
        # fields
        meta.fields = re.findall(r'(?:private|public|protected)\s+\w+\s+(\w+)\s*[;=]', content)
        # methods
        meta.functions = re.findall(r'(?:public|private|protected)\s+(?:static\s+)?(?:\w+\s+)?(\w+)\s*\(', content)
        # routes (Spring Boot)
        meta.routes = re.findall(r'@(?:Get|Post|Put|Delete|Patch|Request)Mapping\s*\(\s*(?:value\s*=\s*)?["\']([^"\']+)["\']', content)
        # JPA entity fields
        meta.fields.extend(re.findall(r'@Column\s*\(\s*(?:name\s*=\s*)?["\']?(\w+)["\']?', content))

        meta.exports = meta.classes + meta.functions

        return meta

    # ── Go 扫描器 ──

    def _scan_go(self, rel_path: str, abs_path: str) -> FileMeta:
        meta = FileMeta(file_path=rel_path, file_type="go")
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except OSError:
            return meta

        # imports
        import_block = re.findall(r'import\s*\((.*?)\)', content, re.DOTALL)
        if import_block:
            meta.imports = re.findall(r'"([^"]+)"', import_block[0])
        else:
            meta.imports = re.findall(r'import\s+"([^"]+)"', content)
        # structs
        meta.classes = re.findall(r'type\s+(\w+)\s+struct', content)
        # functions
        meta.functions = re.findall(r'func\s+(?:\(\w+\s+\*?\w+\)\s+)?(\w+)', content)
        # struct fields
        for struct in meta.classes:
            struct_match = re.search(rf'type\s+{struct}\s+struct\s*\{{([^}}]+)\}}', content)
            if struct_match:
                fields = re.findall(r'(\w+)\s+\w+', struct_match.group(1))
                meta.fields.extend(fields)
        # routes (gin, echo)
        meta.routes = re.findall(r'\.(?:GET|POST|PUT|DELETE|PATCH)\s*\(\s*"([^"]+)"', content)

        meta.exports = meta.classes + meta.functions

        return meta

    # ── Rust 扫描器 ──

    def _scan_rust(self, rel_path: str, abs_path: str) -> FileMeta:
        meta = FileMeta(file_path=rel_path, file_type="rust")
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except OSError:
            return meta

        # use statements
        meta.imports = re.findall(r'use\s+(\S+);', content)
        # structs, enums, traits
        meta.classes = re.findall(r'(?:pub\s+)?(?:struct|enum|trait)\s+(\w+)', content)
        # functions
        meta.functions = re.findall(r'(?:pub\s+)?(?:async\s+)?fn\s+(\w+)', content)
        # struct fields
        for struct in meta.classes:
            struct_match = re.search(rf'struct\s+{struct}\s*\{{([^}}]+)\}}', content)
            if struct_match:
                fields = re.findall(r'(?:pub\s+)?(\w+)\s*:', struct_match.group(1))
                meta.fields.extend(fields)

        meta.exports = meta.classes + meta.functions

        return meta

    # ── Markdown 扫描器（contract.md） ──

    def _scan_markdown(self, rel_path: str, abs_path: str) -> FileMeta:
        meta = FileMeta(file_path=rel_path, file_type="markdown")
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except OSError:
            return meta

        # 提取表格中的字段名
        table_rows = re.findall(r'^\|(\s*\w+\s*)\|', content, re.MULTILINE)
        # 过滤掉表头分隔符（---）和常见非字段表头
        skip_words = {"字段", "名称", "类型", "说明", "field", "name", "type", "description", "---", "table"}
        meta.fields = [f.strip() for f in table_rows if f.strip() and f.strip().lower() not in skip_words]

        return meta

    # ── 配置/环境文件扫描器 ──

    def _scan_config_file(self, rel_path: str, abs_path: str) -> FileMeta:
        """扫描 .env、docker-compose、nginx.conf 等配置文件，提取配置键名"""
        meta = FileMeta(file_path=rel_path, file_type="config")
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except OSError:
            return meta

        fname = os.path.basename(rel_path)

        # .env 文件: KEY=VALUE 格式
        if fname.startswith(".env"):
            meta.fields = re.findall(r'^([A-Z_][A-Z0-9_]*)=', content, re.MULTILINE)
            # 提取引用的服务名/路径: SERVICE_HOST, DATABASE_URL, REDIS_HOST 等
            return meta

        # docker-compose.yml / yaml
        if "docker-compose" in fname or fname == "Makefile":
            # 提取服务名、端口映射、卷挂载路径
            meta.fields = re.findall(r'^  (\w+):', content, re.MULTILINE)  # 服务名
            # 端口: "3000:3000"
            ports = re.findall(r'- "(\d+):\d+"', content)
            meta.fields.extend([f"port_{p}" for p in ports])
            # 环境变量引用
            env_refs = re.findall(r'- (\w+)=', content)
            meta.fields.extend(env_refs)
            return meta

        # nginx.conf: server_name, proxy_pass, listen
        if "nginx" in fname:
            meta.fields = re.findall(r'server_name\s+(\S+);', content)
            meta.fields.extend(re.findall(r'proxy_pass\s+(http://[^;]+);', content))
            meta.fields.extend(re.findall(r'listen\s+(\d+);', content))
            return meta

        # application.yml / application.properties (Java/Spring)
        if fname.startswith("application"):
            meta.fields = re.findall(r'^(\w[\w.-]*):', content, re.MULTILINE)  # YAML key
            # 去掉 common keys
            skip = {"spring", "server", "logging", "management"}
            meta.fields = [f for f in meta.fields if f not in skip]
            return meta

        # config.yml / config.yaml / config.toml
        if "config" in fname:
            meta.fields = re.findall(r'^(\w[\w.-]*):', content, re.MULTILINE)
            meta.fields = [f for f in meta.fields if len(f) >= 3]  # 过滤短 key
            return meta

        # settings.py / conf.py (Python 配置)
        if fname.endswith(("settings.py", "conf.py")):
            meta.fields = re.findall(r'^(\w+)\s*=', content, re.MULTILINE)
            # 去掉 dunder 和 private
            meta.fields = [f for f in meta.fields if not f.startswith("__") and not f.startswith("_")]
            return meta

        # vite.config / next.config / tsconfig / angular.json 等
        # 这些构建工具配置通常不影响运行时字段，但可能涉及路径别名、代理等
        if any(k in fname for k in ("vite.config", "next.config", "nuxt.config", "tsconfig", "angular")):
            # 提取路径别名和代理配置
            aliases = re.findall(r"'@/([^']+)'", content)
            if not aliases:
                aliases = re.findall(r'"@/([^"]+)"', content)
            meta.fields = [f"alias_{a}" for a in aliases]
            # 代理路径
            proxies = re.findall(r'"/api/([^"]+)"', content)
            meta.fields.extend([f"proxy_{p}" for p in proxies])
            return meta

        # 兜底: 提取 KEY=VALUE 和 key: value
        meta.fields = re.findall(r'^(\w+)\s*[=:]', content, re.MULTILINE)
        meta.fields = [f for f in meta.fields if len(f) >= 3]

        return meta

    # ── 通用扫描器（兜底） ──

    def _generic_scan(self, rel_path: str, abs_path: str) -> FileMeta:
        meta = FileMeta(file_path=rel_path, file_type="unknown")
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except OSError:
            return meta

        # 通用 import 提取
        meta.imports = re.findall(r'(?:import|from|use|using)\s+(\S+)', content)
        # 通用 class/function 提取
        meta.classes = re.findall(r'(?:class|interface|struct|enum|trait)\s+(\w+)', content)
        meta.functions = re.findall(r'(?:function|def|func|fn)\s+(\w+)', content)

        meta.exports = meta.classes + meta.functions

        return meta

    # ── contract 字段提取 ──

    def _extract_contract_fields(self, rel_path: str, meta: FileMeta) -> None:
        """从 contract.md 等文档中提取表字段定义"""
        try:
            abs_path = os.path.join(os.path.dirname(rel_path), os.path.basename(rel_path))
            # rel_path 已经是相对于 workdir 的路径
            pass
        except Exception:
            return

        # 解析 contract.md 中的表结构
        # 通常格式: ## 表名 或 ### table_name 后面跟表格
        # 直接从 meta.fields 获取字段列表
        # 尝试按表格分组（每个表格对应一个表）
        try:
            workdir = ""  # 由调用者设置
        except Exception:
            return

        # 简化处理：把 contract.md 的所有字段都记到一个通用的 "contract" 键下
        if meta.fields:
            self.contract_fields["contract"] = meta.fields

    # ── 关联构建 ──

    def _build_import_relations(self, workdir: str) -> None:
        """基于 import 关系建立文件间关联"""
        for file_path, meta in self.file_meta.items():
            for imp in meta.imports:
                # 尝试将 import 路径映射到项目内的文件
                resolved = self._resolve_import(file_path, imp, workdir)
                if resolved and resolved != file_path:
                    self._add_relation(file_path, resolved, "import")

    def _resolve_import(self, from_file: str, import_path: str, workdir: str) -> str | None:
        """将 import 路径解析为项目内的相对文件路径"""
        # Python: app.models.user → app/models/user.py
        if from_file.endswith(".py"):
            if import_path.startswith(("app.", "src.")):
                py_path = import_path.replace(".", "/") + ".py"
                if py_path in self.file_meta:
                    return py_path
                # 也检查模块目录下的 __init__.py
                init_path = py_path.rsplit("/", 1)[0] + "/__init__.py" if "/" in py_path else "__init__.py"
                if init_path in self.file_meta:
                    return init_path
            # 相对 import: .models → 当前目录/models
            if import_path.startswith("."):
                from_dir = os.path.dirname(from_file)
                resolved = os.path.normpath(f"{from_dir}/{import_path}").replace("\\", "/")
                for ext in (".py", "/__init__.py"):
                    candidate = resolved + ext if not resolved.endswith("/") else resolved + "__init__.py"
                    if candidate in self.file_meta:
                        return candidate
            return None

        # TypeScript/JavaScript: ./api/request → api/request.ts
        if from_file.endswith((".ts", ".tsx", ".js", ".jsx", ".vue")):
            from_dir = os.path.dirname(from_file)
            if import_path.startswith(".") or import_path.startswith("@/"):
                # 路径别名 @/ → src/
                search_path = import_path.replace("@/", "src/") if import_path.startswith("@/") else import_path
                resolved = os.path.normpath(f"{from_dir}/{search_path}").replace("\\", "/")
                # 尝试多种扩展名
                for ext in (".ts", ".tsx", ".js", ".jsx", ".vue", "/index.ts", "/index.js"):
                    candidate = resolved + ext
                    if candidate in self.file_meta:
                        return candidate
                # 不带扩展名的 import
                if resolved in self.file_meta or any(s.startswith(resolved + ".") or s.startswith(resolved + "/") for s in self.file_meta):
                    return resolved
            # bare import: 'vue', 'axios' 等 → 跳过（外部库）
            return None

        # Java: com.example.app.model.User → src/main/java/com/example/app/model/User.java
        if from_file.endswith(".java"):
            if "." in import_path and not import_path.startswith(("java.", "javax.", "org.", "net.", "io.", "com.sun.")):
                # 尝试映射到项目文件
                java_path = "src/main/java/" + import_path.replace(".", "/") + ".java"
                if java_path in self.file_meta:
                    return java_path
                java_path = "src/test/java/" + import_path.replace(".", "/") + ".java"
                if java_path in self.file_meta:
                    return java_path
            return None

        # Go: 项目内 import
        if from_file.endswith(".go"):
            # Go import 通常是完整路径如 "github.com/xxx/yyy"，或相对路径
            if import_path.startswith(".") or "/" not in import_path:
                from_dir = os.path.dirname(from_file)
                resolved = os.path.normpath(f"{from_dir}/{import_path}").replace("\\", "/")
                if resolved in self.file_meta:
                    return resolved
            return None

        return None

    def _build_symbol_share_relations(self) -> None:
        """基于符号（字段/类/函数名）共享建立关联"""
        # 收集每个符号出现在哪些文件中
        symbol_files: dict[str, list[str]] = {}
        for file_path, meta in self.file_meta.items():
            all_symbols = set(meta.fields + meta.classes + meta.exports)
            for sym in all_symbols:
                if sym and len(sym) >= 2:  # 过滤单字符
                    if sym not in symbol_files:
                        symbol_files[sym] = []
                    symbol_files[sym].append(file_path)

        # 只保留出现在多个文件中的符号（字段级共享才有意义）
        for sym, files in symbol_files.items():
            if len(files) < 2:
                continue
            for i, f1 in enumerate(files):
                for f2 in files[i + 1:]:
                    self._add_relation(f1, f2, "field_share", sym)

    def _build_api_route_relations(self) -> None:
        """建立后端路由 ↔ 前端 API 调用的关联"""
        # 收集所有路由定义
        route_files: dict[str, list[str]] = {}  # route_path → [file_paths]
        for file_path, meta in self.file_meta.items():
            for route in meta.routes:
                if route not in route_files:
                    route_files[route] = []
                route_files[route].append(file_path)

        # 收集所有 API 调用
        call_files: dict[str, list[str]] = {}  # route_path → [file_paths]
        for file_path, meta in self.file_meta.items():
            for call in meta.api_calls:
                if call not in call_files:
                    call_files[call] = []
                call_files[call].append(file_path)

        # 匹配：后端定义路由 + 前端调用了相同路径
        for route, backend_files in route_files.items():
            # 标准化路由路径用于匹配
            normalized = route.rstrip("/")
            for call_path, frontend_files in call_files.items():
                call_normalized = call_path.rstrip("/")
                if normalized == call_normalized or call_normalized.endswith(normalized):
                    for bf in backend_files:
                        for ff in frontend_files:
                            if bf != ff:
                                self._add_relation(bf, ff, "api_call", normalized)

    def _build_contract_field_relations(self) -> None:
        """建立 contract.md 字段 ↔ 源文件字段的关联"""
        if not self.contract_fields:
            return

        all_contract_fields = set()
        for fields in self.contract_fields.values():
            all_contract_fields.update(fields)

        if not all_contract_fields:
            return

        # 找到 contract.md 文件
        contract_files = [fp for fp in self.file_meta if fp.endswith("contract.md") or "contract" in fp.lower()]
        if not contract_files:
            return

        contract_file = contract_files[0]

        # 检查每个源文件是否使用了 contract 中的字段
        for file_path, meta in self.file_meta.items():
            if file_path == contract_file:
                continue
            file_symbols = set(meta.fields + meta.classes + meta.exports)
            shared = file_symbols & all_contract_fields
            if shared:
                self._add_relation(file_path, contract_file, "contract_field", *list(shared)[:5])

    def _build_config_relations(self) -> None:
        """建立配置文件 ↔ 源代码的关联。

        例如：
        - .env 中定义了 DATABASE_URL，代码中引用了该变量名
        - docker-compose.yml 中定义了服务名和端口，代码中有对应配置
        - application.yml 中有 spring.datasource.url，代码中有对应读取
        """
        # 收集配置文件中的键名（转大写用于匹配）
        config_files: dict[str, FileMeta] = {}
        config_keys: dict[str, list[str]] = {}  # upper_key → [config_file_paths]
        for fp, meta in self.file_meta.items():
            if meta.file_type != "config":
                continue
            config_files[fp] = meta
            for key in meta.fields:
                upper = key.upper()
                # 跳过构建工具别名（alias_xxx）和代理（proxy_xxx）— 这些不影响字段一致性
                if upper.startswith("ALIAS_") or upper.startswith("PROXY_"):
                    continue
                if upper not in config_keys:
                    config_keys[upper] = []
                config_keys[upper].append(fp)

        if not config_keys:
            return

        # 收集源代码中的字段名
        source_symbols: dict[str, list[str]] = {}  # upper_name → [source_file_paths]
        for fp, meta in self.file_meta.items():
            if meta.file_type == "config" or meta.file_type == "markdown":
                continue
            # 字段名和类名转大写用于匹配
            for sym in meta.fields + meta.classes:
                upper = sym.upper()
                if upper not in source_symbols:
                    source_symbols[upper] = []
                source_symbols[upper].append(fp)

        # 匹配：配置键名和代码字段名（不区分大小写）
        matched_keys = set(config_keys.keys()) & set(source_symbols.keys())
        if not matched_keys:
            return

        # 建立关联
        for key in matched_keys:
            for cf in config_keys[key]:
                for sf in source_symbols[key]:
                    if cf != sf:
                        self._add_relation(sf, cf, "config_key", key)

    # ── 辅助方法 ──

    def _add_relation(self, file_a: str, file_b: str, rel_type: str, *symbols: str) -> None:
        """添加或更新两个文件间的关联"""
        if file_a not in self.relations:
            self.relations[file_a] = {}
        if file_b not in self.relations[file_a]:
            self.relations[file_a][file_b] = FileRelation(file_path=file_b)
        rel = self.relations[file_a][file_b]
        if rel_type not in rel.relation_types:
            rel.relation_types.append(rel_type)
        for sym in symbols:
            if sym not in rel.shared_symbols:
                rel.shared_symbols.append(sym)

    # ── 缓存 ──

    def _try_load_cache(self, cache_path: str, workdir: str) -> bool:
        """尝试从缓存加载图谱，检查文件 mtime 是否变化"""
        if not os.path.isfile(cache_path):
            return False

        with open(cache_path, "r", encoding="utf-8") as f:
            cache = json.load(f)

        cached_mtimes = cache.get("file_mtimes", {})
        if not cached_mtimes:
            return False

        # 检查每个缓存文件的 mtime
        current_files = self._collect_source_files(workdir)
        current_mtimes = {}
        for rel_path, abs_path in current_files:
            try:
                current_mtimes[rel_path] = os.path.getmtime(abs_path)
            except OSError:
                return False  # 文件不存在，需要重建

        # 如果文件列表或 mtime 有变化，缓存失效
        if set(cached_mtimes.keys()) != set(current_mtimes.keys()):
            return False

        for path, mtime in current_mtimes.items():
            if abs(cached_mtimes.get(path, 0) - mtime) > 0.001:
                return False

        # 缓存有效，加载
        self.relations.clear()
        self.file_meta.clear()
        self.contract_fields.clear()

        for f_path, rels in cache.get("relations", {}).items():
            self.relations[f_path] = {}
            for r_path, r_data in rels.items():
                self.relations[f_path][r_path] = FileRelation(
                    file_path=r_data["file_path"],
                    relation_types=r_data.get("relation_types", []),
                    shared_symbols=r_data.get("shared_symbols", []),
                )

        for f_path, m_data in cache.get("file_meta", {}).items():
            self.file_meta[f_path] = FileMeta(
                file_path=m_data["file_path"],
                file_type=m_data.get("file_type", ""),
                imports=m_data.get("imports", []),
                exports=m_data.get("exports", []),
                fields=m_data.get("fields", []),
                functions=m_data.get("functions", []),
                classes=m_data.get("classes", []),
                routes=m_data.get("routes", []),
                api_calls=m_data.get("api_calls", []),
            )

        self.contract_fields = cache.get("contract_fields", {})

        return True

    def _save_cache(self, cache_path: str) -> None:
        """保存图谱到缓存文件"""
        # 构建可序列化的数据
        relations_data = {}
        for f_path, rels in self.relations.items():
            relations_data[f_path] = {}
            for r_path, rel in rels.items():
                relations_data[f_path][r_path] = {
                    "file_path": rel.file_path,
                    "relation_types": rel.relation_types,
                    "shared_symbols": rel.shared_symbols,
                }

        meta_data = {}
        for f_path, meta in self.file_meta.items():
            meta_data[f_path] = {
                "file_path": meta.file_path,
                "file_type": meta.file_type,
                "imports": meta.imports,
                "exports": meta.exports,
                "fields": meta.fields,
                "functions": meta.functions,
                "classes": meta.classes,
                "routes": meta.routes,
                "api_calls": meta.api_calls,
            }

        # 构建 file_mtimes
        file_mtimes = {}
        for f_path, meta in self.file_meta.items():
            abs_path = f_path  # 简化：用相对路径
            # 需要获取绝对路径的 mtime
            # 这里由调用者在 workdir 上下文中处理
            file_mtimes[f_path] = 0  # 占位，实际 mtime 在 build_or_load 中填充

        # 重新获取正确的 mtime
        try:
            cache_dir = os.path.dirname(cache_path)
            file_mtimes = {}
            for f_path in self.file_meta:
                abs_path = os.path.join(cache_dir, f_path.replace("/", os.sep))
                try:
                    file_mtimes[f_path] = os.path.getmtime(abs_path)
                except OSError:
                    pass
        except Exception:
            pass

        data = {
            "file_mtimes": file_mtimes,
            "relations": relations_data,
            "file_meta": meta_data,
            "contract_fields": self.contract_fields,
        }

        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)


def _infer_target_files(task: dict, workdir: str) -> list[str]:
    """从任务描述中推断本次任务可能修改的文件列表。

    优先从 description 中正则提取具体文件路径；
    若提取不到，退化为按角色返回 workdir 下已有源文件的子集。
    """
    description = task.get("description", "")
    design_refs = task.get("design_refs", [])
    role_key = task.get("role_key", "")

    target_files = set()

    if description:
        # 1. 从 description 中提取引号内的文件路径
        quoted_files = re.findall(r'["\']([\w/\\.-]+\.\w+)["\']', description)
        for f in quoted_files:
            if any(f.endswith(ext) for ext in _SCANNABLE_EXTENSIONS) and not f.startswith("http"):
                target_files.add(f)

        # 2. 从 description 中提取已知扩展名的文件名（不在引号内的也提取）
        all_files = re.findall(r'([\w/\\.-]+\.(?:py|ts|tsx|js|jsx|vue|java|go|rs|cs|kt|swift|php|rb))', description)
        for f in all_files:
            target_files.add(f)

    if design_refs:
        # 3. 从 design_refs 中提取相关设计文档
        for ref in design_refs:
            if isinstance(ref, str) and ref.endswith(".md"):
                module_name = ref.replace("docs/design/", "").replace(".md", "").replace("-", "_")
                for ext in (".py", ".ts", ".java", ".go"):
                    candidate = f"app/{module_name}{ext}"
                    target_files.add(candidate)

    # 4. 兜底：当 description 中无具体文件路径时，按角色返回 workdir 已有源文件
    if not target_files and workdir and os.path.isdir(workdir):
        backend_exts = {".py", ".java", ".go", ".rs", ".rb", ".php", ".cs", ".kt", ".swift"}
        frontend_exts = {".ts", ".tsx", ".js", ".jsx", ".vue"}
        is_frontend = any(kw in role_key for kw in ("frontend", "devops", "qa"))
        filter_exts = frontend_exts if is_frontend else backend_exts

        try:
            for root, dirs, files in os.walk(workdir):
                dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".")]
                for fname in files:
                    ext = os.path.splitext(fname)[1].lower()
                    if ext in filter_exts:
                        rel = os.path.relpath(os.path.join(root, fname), workdir).replace("\\", "/")
                        target_files.add(rel)
        except OSError:
            pass

    result = list(target_files)
    if result:
        logger.info(f"[代码图谱] 推断目标文件 {len(result)} 个: {result[:5]}{'...' if len(result) > 5 else ''}")
    return result[:10]
