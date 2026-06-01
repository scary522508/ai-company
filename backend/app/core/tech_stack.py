"""技术栈解析与强制执行模块。

从 docs/design/tech-stack.md 解析结构化的技术选型信息，
为 decomposer、executor、checker 提供技术栈感知能力。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class TechStack:
    backend_language: str | None = None       # "java", "python", "go", "typescript"
    backend_framework: str | None = None      # "spring boot", "fastapi", "gin", "express", "nestjs"
    backend_build_tool: str | None = None     # "maven", "gradle", "pip", "go modules", "npm"
    backend_orm: str | None = None            # "jpa/hibernate", "sqlalchemy", "gorm", "prisma"
    backend_test_framework: str | None = None  # "junit", "pytest", "go test", "jest"
    frontend_framework: str | None = None     # "react", "vue", "next.js"
    frontend_language: str | None = None      # "typescript", "javascript"
    database: str | None = None               # "postgresql", "mysql", "sqlite"
    cache: str | None = None                  # "redis", "memcached"


def normalize_tech_value(raw: str) -> str:
    """规范化技术名称：去版本号、小写、去空格。

    'Java 17' -> 'java'
    'Spring Boot 3.x' -> 'spring boot'
    'Maven' -> 'maven'
    """
    cleaned = re.sub(r'\s*\d+[\d.xX]*', '', raw).strip()
    cleaned = re.sub(r'\s+', ' ', cleaned)
    return cleaned.lower()


def parse_tech_stack_from_file(tech_stack_path: str) -> TechStack | None:
    """从 docs/design/tech-stack.md 解析技术栈。

    支持中英文标题和表格格式。
    解析失败返回 None（调用者应 fallback 到 Python 默认）。
    """
    if not tech_stack_path or not os.path.isfile(tech_stack_path):
        return None

    try:
        with open(tech_stack_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
    except Exception:
        return None

    if not content.strip():
        return None

    sections = _split_into_subsections(content)
    kwargs: dict[str, str] = {}

    if sections:
        for title, body in sections:
            title_lower = title.lower()
            if "后端" in title or "backend" in title_lower:
                _parse_table_rows(body, _BACKEND_ROW_MAP, kwargs)
            elif "前端" in title or "frontend" in title_lower:
                _parse_table_rows(body, _FRONTEND_ROW_MAP, kwargs)
            elif "数据" in title or "存储" in title or "database" in title_lower or "storage" in title_lower:
                _parse_table_rows(body, _DATA_ROW_MAP, kwargs)
            elif "部署" in title or "deploy" in title_lower:
                _parse_table_rows(body, _DEPLOY_ROW_MAP, kwargs)
    else:
        # 无 ### 子标题时，对整个内容分别用各映射解析
        # 注意：不合并 map，因为 "语言" 在 backend/frontend map 中映射不同
        _parse_table_rows(content, _BACKEND_ROW_MAP, kwargs)
        _parse_table_rows(content, _FRONTEND_ROW_MAP, kwargs)
        _parse_table_rows(content, _DATA_ROW_MAP, kwargs)

    if not kwargs.get("backend_language"):
        return None

    return TechStack(**kwargs)


def extract_tech_stack_signals(text: str) -> dict[str, str]:
    """从 PRD/需求文本中提取技术栈信号，返回 {字段: 值}。

    用于在 design_prompt 生成前预检测用户的技术栈意图，
    并注入为显式约束，防止 LLM 偏离。
    """
    if not text:
        return {}

    signals: dict[str, str] = {}
    text_lower = text.lower()

    # 后端语言检测（按优先级匹配）
    _JAVA_KEYWORDS = [
        "spring boot", "springboot", "maven", "gradle", "pom.xml",
        "jpa", "hibernate", "okhttp", "resttemplate",
        "junit", "mockito", "tomcat", "@restcontroller",
        "application.yml", "application.properties",
        "eclipse-temurin", "java 17", "java 21", "java 8",
        "try-with-resources", "@springbootapplication",
    ]
    _PYTHON_KEYWORDS = [
        "fastapi", "flask", "django", "uvicorn", "sqlalchemy",
        "pydantic", "pytest", "requirements.txt", "pyproject.toml",
        "asyncio", "ruff",
    ]
    _GO_KEYWORDS = [
        "gin", "echo", "gorm", "go.mod", "go test",
        "net/http",
    ]
    _TS_KEYWORDS = [
        "express", "nestjs", "nestjs", "prisma",
        "typeorm", "tsconfig",
    ]

    java_score = sum(1 for k in _JAVA_KEYWORDS if k in text_lower)
    python_score = sum(1 for k in _PYTHON_KEYWORDS if k in text_lower)
    go_score = sum(1 for k in _GO_KEYWORDS if k in text_lower)
    ts_score = sum(1 for k in _TS_KEYWORDS if k in text_lower)

    scores = {"java": java_score, "python": python_score, "go": go_score, "typescript": ts_score}
    best_lang = max(scores, key=scores.get)
    if scores[best_lang] >= 2:
        signals["backend_language"] = best_lang

    # 框架检测
    if "spring boot" in text_lower or "springboot" in text_lower:
        signals["backend_framework"] = "spring boot"
    elif "fastapi" in text_lower:
        signals["backend_framework"] = "fastapi"
    elif "flask" in text_lower:
        signals["backend_framework"] = "flask"
    elif "django" in text_lower:
        signals["backend_framework"] = "django"
    elif "gin" in text_lower:
        signals["backend_framework"] = "gin"
    elif "express" in text_lower:
        signals["backend_framework"] = "express"
    elif "nestjs" in text_lower:
        signals["backend_framework"] = "nestjs"

    # 构建工具检测
    if "maven" in text_lower:
        signals["backend_build_tool"] = "maven"
    elif "gradle" in text_lower:
        signals["backend_build_tool"] = "gradle"

    # 前端框架检测
    if "react" in text_lower and "vue" not in text_lower:
        signals["frontend_framework"] = "react"
    elif "vue" in text_lower:
        signals["frontend_framework"] = "vue"
    elif "next.js" in text_lower or "nextjs" in text_lower:
        signals["frontend_framework"] = "next.js"

    # 数据库检测
    if "postgresql" in text_lower or "postgres" in text_lower:
        signals["database"] = "postgresql"
    elif "mysql" in text_lower:
        signals["database"] = "mysql"

    return signals


def build_prd_tech_constraint(signals: dict[str, str]) -> str:
    """根据 PRD 技术栈信号生成强约束文本，注入到 design_prompt 中。"""
    if not signals:
        return ""

    lines = ["【PRD 技术栈约束 — 必须严格遵守，不得替换】"]

    lang_map = {
        "java": "Java（禁止使用 Python、FastAPI、Flask、Django）",
        "python": "Python（禁止使用 Java、Spring Boot、Maven）",
        "go": "Go（禁止使用 Python、Java）",
        "typescript": "TypeScript（禁止使用 Python、Java 作为后端语言）",
    }
    lang = signals.get("backend_language", "")
    if lang in lang_map:
        lines.append(f"后端语言: {lang_map[lang]}")

    fw = signals.get("backend_framework", "")
    if fw:
        lines.append(f"后端框架: {fw}")

    bt = signals.get("backend_build_tool", "")
    if bt:
        lines.append(f"构建工具: {bt}")

    fe = signals.get("frontend_framework", "")
    if fe:
        lines.append(f"前端框架: {fe}")

    db = signals.get("database", "")
    if db:
        lines.append(f"数据库: {db}")

    lines.append("以上技术栈从 PRD 中提取，你在设计文档中必须使用完全相同的技术栈，不得替换为其他技术。")
    return "\n".join(lines) + "\n"


# ── 行键映射 ──────────────────────────────────────────────

_BACKEND_ROW_MAP: dict[str, str] = {
    "语言": "backend_language",
    "后端语言": "backend_language",
    "框架": "backend_framework",
    "后端框架": "backend_framework",
    "构建工具": "backend_build_tool",
    "后端构建工具": "backend_build_tool",
    "orm": "backend_orm",
    "ORM": "backend_orm",
    "测试": "backend_test_framework",
    "测试（后端）": "backend_test_framework",
    "测试框架": "backend_test_framework",
    "后端测试框架": "backend_test_framework",
    "language": "backend_language",
    "framework": "backend_framework",
    "build tool": "backend_build_tool",
    "build_tool": "backend_build_tool",
}

_FRONTEND_ROW_MAP: dict[str, str] = {
    "框架": "frontend_framework",
    "前端框架": "frontend_framework",
    "语言": "frontend_language",
    "前端语言": "frontend_language",
    "framework": "frontend_framework",
    "language": "frontend_language",
}

_DATA_ROW_MAP: dict[str, str] = {
    "数据库": "database",
    "缓存": "cache",
    "database": "database",
    "cache": "cache",
}

_DEPLOY_ROW_MAP: dict[str, str] = {}


# ── 内部解析工具 ──────────────────────────────────────────

def _split_into_subsections(content: str) -> list[tuple[str, str]]:
    """按 ### 标题拆分，返回 (标题, 内容) 列表。"""
    parts = re.split(r'\n(###\s+.+?)\n', content)
    result = []
    for i in range(1, len(parts), 2):
        title = parts[i].lstrip("#").strip()
        body = parts[i + 1] if i + 1 < len(parts) else ""
        result.append((title, body))
    return result


def _parse_markdown_table(table_text: str) -> list[dict[str, str]]:
    """解析 Markdown 表格为字典列表。自动跳过非表格行。"""
    lines = table_text.strip().split("\n")
    # 只保留以 | 开头或以 | 结尾的表格行
    table_lines = [l for l in lines if l.strip().startswith("|") or l.strip().endswith("|")]
    if len(table_lines) < 2:
        return []
    headers = [c.strip() for c in table_lines[0].strip("|").split("|")]
    # 找到分隔行（---）的索引，跳过它
    rows = []
    start = 1
    for i, line in enumerate(table_lines[1:], 1):
        if re.match(r'\|[\s\-:]+\|', line.strip()):
            start = i + 1
            break
        # 没有分隔行，直接当作数据行
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) == len(headers) and any(c for c in cells):
            rows.append(dict(zip(headers, cells)))

    for line in table_lines[start:]:
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) == len(headers) and any(c for c in cells):
            rows.append(dict(zip(headers, cells)))
    return rows


def _parse_table_rows(body: str, row_map: dict[str, str], out: dict[str, str]) -> None:
    """从 markdown 表格中按行键映射提取字段。"""
    rows = _parse_markdown_table(body)
    for row in rows:
        # 匹配"层面"列：支持多种表头命名
        key = ""
        for k in ("层面", "层次", "层级", "层", "Layer", "Aspect", "类别", "模块"):
            if row.get(k):
                key = row[k]
                break

        # 匹配"技术"列：支持多种表头命名
        value = ""
        for v in ("技术", "技术选型", "Technology", "Tech", "方案"):
            if row.get(v):
                value = row[v]
                break

        if not key or not value:
            continue

        # 去除 markdown 加粗标记（**后端语言** → 后端语言）
        key = re.sub(r'\*+', '', key).strip()
        value = re.sub(r'\*+', '', value).strip()

        field_name = row_map.get(key)
        if field_name:
            out[field_name] = normalize_tech_value(value)


# ── 约束块生成 ────────────────────────────────────────────

_FORBIDDEN_MAP: dict[str, str] = {
    "java": "Python, FastAPI, Flask, Django, requirements.txt, pyproject.toml, "
            "uvicorn, SQLAlchemy, Pydantic, pytest, ruff, conftest.py",
    "python": "Java, Spring Boot, Maven, Gradle, pom.xml, build.gradle, "
              "JPA, Hibernate, Application.java",
    "go": "Python, Java, requirements.txt, pyproject.toml, pom.xml, "
          "SQLAlchemy, Spring Boot, FastAPI",
    "typescript": "Python, Java, requirements.txt, pyproject.toml, pom.xml, "
                  "SQLAlchemy, Spring Boot (后端部分)",
}


def build_tech_stack_constraint_block(tech_stack: TechStack) -> str:
    """生成强制性的技术栈约束提示块，注入到 executor prompt 中。"""
    if not tech_stack or not tech_stack.backend_language:
        return ""

    lang = tech_stack.backend_language.lower()
    forbidden = _FORBIDDEN_MAP.get(lang, "（无特定禁止项）")

    lines = [
        "【技术栈约束 — 违反将导致任务失败】",
        f"后端语言: {lang.upper()}",
    ]
    if tech_stack.backend_framework:
        lines.append(f"后端框架: {tech_stack.backend_framework}")
    if tech_stack.backend_build_tool:
        lines.append(f"构建工具: {tech_stack.backend_build_tool}")
    if tech_stack.backend_orm:
        lines.append(f"ORM: {tech_stack.backend_orm}")
    if tech_stack.backend_test_framework:
        lines.append(f"测试框架: {tech_stack.backend_test_framework}")
    if tech_stack.frontend_framework:
        lines.append(f"前端框架: {tech_stack.frontend_framework}")

    lines.extend([
        "你必须使用上述技术栈。禁止使用其他语言或框架。",
        f"禁止使用: {forbidden}",
        "先 Read docs/design/tech-stack.md 确认完整技术选型。",
    ])
    return "\n".join(lines) + "\n"


# ── 自测提示生成 ──────────────────────────────────────────

def build_self_test_hint(tech_stack: TechStack, role_key: str) -> str:
    """根据技术栈生成角色对应的自测要求提示。"""
    if role_key not in ("backend_dev", "frontend_dev"):
        return ""

    if "frontend" in role_key:
        return (
            "代码编写完成后，请执行以下自测：\n"
            "- 确保代码无语法错误（npx tsc --noEmit 或 npm run build）\n"
            "- 创建对应的测试文件并编写测试用例（至少 3 个：正常流程、参数校验、边界条件）\n"
            "- 运行测试并报告结果\n"
            "- 确保构建无报错\n"
        )

    lang = (tech_stack.backend_language or "python").lower()
    hints = {
        "java": (
            "代码编写完成后，请执行以下自测：\n"
            "- 确保代码无编译错误（mvn compile）\n"
            "- 创建对应的单元测试文件（src/test/java/...Test.java）并编写测试用例\n"
            "  至少 3 个测试用例（正常流程、参数校验、边界条件）\n"
            "- 运行测试并报告结果（mvn test）\n"
            "- 确保代码符合 CheckStyle 规范\n"
        ),
        "python": (
            "代码编写完成后，请执行以下自测：\n"
            "- 确保代码无语法错误（python -m py_compile）\n"
            "- 创建对应的单元测试文件（tests/test_xxx.py）并编写测试用例\n"
            "  至少 3 个测试用例（正常流程、参数校验、边界条件）\n"
            "- 运行测试并报告结果（pytest）\n"
            "- 运行 ruff check 确保代码规范\n"
        ),
        "go": (
            "代码编写完成后，请执行以下自测：\n"
            "- 确保代码无编译错误（go build ./...）\n"
            "- 创建对应的测试文件（xxx_test.go）并编写测试用例\n"
            "  至少 3 个测试用例（正常流程、参数校验、边界条件）\n"
            "- 运行测试并报告结果（go test ./...）\n"
            "- 运行 go vet 检查代码规范\n"
        ),
        "typescript": (
            "代码编写完成后，请执行以下自测：\n"
            "- 确保代码无类型错误（npx tsc --noEmit）\n"
            "- 创建对应的单元测试文件并编写测试用例\n"
            "  至少 3 个测试用例（正常流程、参数校验、边界条件）\n"
            "- 运行测试并报告结果（npm test）\n"
            "- 运行 eslint 检查代码规范\n"
        ),
    }
    return hints.get(lang, hints["python"])


# ── 安全模板生成 ──────────────────────────────────────────

def build_security_hint(tech_stack: TechStack) -> str:
    """根据技术栈生成安全基础设施的额外提示。"""
    lang = (tech_stack.backend_language or "python").lower()
    fw = (tech_stack.backend_framework or "").lower()

    hints = {
        "java": (
            "使用 Spring Security 或自定义 Filter 实现：\n"
            "- 认证（API Key 或 JWT）\n"
            "- CORS 配置（在 application.yml 或 WebMvcConfigurer 中配置）\n"
            "- 输入校验（使用 @Valid + Bean Validation 注解）\n"
        ),
        "python": (
            "使用 FastAPI Depends 工具实现：\n"
            "- 认证（auth.py，API Key 或 JWT）\n"
            "- CORS 配置（在 FastAPI app 初始化中配置）\n"
            "- 输入校验（确保所有 API 路由参数使用 Pydantic model 验证）\n"
            "【关键】config.py 中的 Settings(BaseSettings) 必须设置 extra='ignore'。\n"
            "CORS_ORIGINS 必须包含 http://localhost:5173。\n"
        ),
        "go": (
            "使用 Gin middleware 或自定义 middleware 实现：\n"
            "- 认证（JWT middleware）\n"
            "- CORS 配置（使用 gin-contrib/cors）\n"
            "- 输入校验（使用 validator 包或手动校验）\n"
        ),
        "typescript": (
            "使用 Express/NestJS middleware 实现：\n"
            "- 认证（express-jwt 或 Passport.js）\n"
            "- CORS 配置（cors 中间件）\n"
            "- 输入校验（使用 class-validator 或 zod）\n"
            "- 安全头（helmet 中间件）\n"
        ),
    }
    return hints.get(lang, hints["python"])


# ── Scaffolding 模板生成 ──────────────────────────────────

def get_scaffolding_templates(tech_stack: TechStack) -> dict[str, dict]:
    """根据技术栈返回 9 个 scaffolding 任务字典。

    键名与 decomposer.py 中的常量名一致。
    """
    lang = (tech_stack.backend_language or "python").lower()

    builders = {
        "java": _build_java_templates,
        "python": _build_python_templates,
        "go": _build_go_templates,
        "typescript": _build_ts_templates,
    }
    build_fn = builders.get(lang, _build_python_templates)
    return build_fn(tech_stack)


def _get_default_scaffolding_map() -> dict[str, dict]:
    """Fallback：返回 Python 默认 scaffolding 映射。

    当 tech-stack.md 不存在或无法解析时使用。
    """
    return _build_python_templates(TechStack(backend_language="python"))


# ── Java 模板 ─────────────────────────────────────────────

def _build_java_templates(ts: TechStack) -> dict[str, dict]:
    fw = ts.backend_framework or "spring boot"
    return {
        "backend_core": {
            "name": "[基建] 后端核心骨架",
            "role_key": "backend_senior",
            "depends_on": [],
            "design_refs": ["docs/design/tech-stack.md", "docs/design/architecture.md"],
            "target_files": [
                "pom.xml",
                "src/main/java/com/app/Application.java",
                "src/main/resources/application.yml",
                ".env.example",
                ".gitignore",
            ],
            "description": (
                "搭建 Java 后端项目核心骨架文件。"
                "先用 Read 阅读 docs/design/tech-stack.md 和 docs/design/architecture.md。"
                "创建：Maven 项目配置（pom.xml，含 Spring Boot starter web/data-jpa/test 依赖）、"
                "Spring Boot 启动类（Application.java，含 @SpringBootApplication 和 main 方法）、"
                "应用配置文件（application.yml，含 server.port、数据库连接、日志配置等）、"
                "健康检查端点（HealthController，映射 /api/health，返回 {\"status\": \"UP\"}）。"
                "同时创建：.env.example（列出所有需要的环境变量及示例值）、"
                ".gitignore（Java 标准：target/、.idea/、*.class、.env 等）。"
                "只创建这些核心文件，不实现业务逻辑。"
            ),
            "_is_scaffolding": True,
        },
        "backend_db": {
            "name": "[基建] 数据库模型与连接",
            "role_key": "backend_senior",
            "depends_on": ["[基建] 后端核心骨架"],
            "design_refs": ["docs/design/tech-stack.md", "docs/design/database.md"],
            "target_files": [
                "src/main/java/com/app/config/DatabaseConfig.java",
                "src/main/java/com/app/model/BaseEntity.java",
                "src/main/java/com/app/model/",
                "src/main/resources/application.yml",
            ],
            "description": (
                "搭建数据库基础设施。"
                "先用 Read 阅读 docs/design/database.md 获取所有表结构设计。"
                "创建：JPA 数据库配置（DatabaseConfig.java）、"
                "JPA 基类（BaseEntity.java，含 id/createdAt/updatedAt 通用字段）、"
                "根据设计文档创建所有数据库实体类（JPA Entity，使用 @Entity @Table 注解）。"
                "必须为设计文档中的每张表都创建对应的 Entity 类，字段名和类型严格匹配。"
                "在 application.yml 中配置数据源连接信息。"
            ),
            "_is_scaffolding": True,
        },
        "backend_api": {
            "name": "[基建] API 路由框架与工具",
            "role_key": "backend_senior",
            "depends_on": ["[基建] 后端核心骨架"],
            "design_refs": ["docs/design/tech-stack.md", "docs/design/api-protocol.md"],
            "target_files": [
                "src/main/java/com/app/controller/",
                "src/main/java/com/app/dto/",
                "src/main/java/com/app/dto/ApiResponse.java",
                "src/main/java/com/app/util/",
            ],
            "description": (
                "搭建 API 基础设施。"
                "先用 Read 阅读 docs/design/api-protocol.md 获取接口规范。"
                "创建：统一响应格式（ApiResponse.java，含 code/message/data 字段）、"
                "DTO 目录结构（dto/ 包）、工具类目录（util/ 包，如分页工具）、"
                "全局异常处理器（@ControllerAdvice）。"
                "只创建框架不实现具体 Controller。"
            ),
            "_is_scaffolding": True,
        },
        "deploy": {
            "name": "[基建] 第三方服务启动脚本",
            "role_key": "backend_senior",
            "depends_on": ["[基建] 后端核心骨架", "[基建] 数据库模型与连接"],
            "design_refs": ["docs/design/tech-stack.md", "docs/design/database.md"],
            "target_files": ["docker-compose.yml", "scripts/start_services.sh"],
            "description": (
                "创建第三方服务（PostgreSQL、Redis）的 docker-compose 配置和启动脚本。"
                "先用 Read 阅读 docs/design/tech-stack.md 和 docs/design/database.md 获取技术栈信息。"
                "创建：\n"
                "1. docker-compose.yml — 只包含 PostgreSQL 和 Redis 服务\n"
                "2. scripts/start_services.sh — 检测端口 5432/6379，未运行则 docker-compose up -d\n"
                "不需要创建 Dockerfile、不需要 Nginx/SSL 配置。"
            ),
            "_is_scaffolding": True,
        },
        "dev_scripts": {
            "name": "[基建] 开发环境启动/停止脚本",
            "role_key": "backend_senior",
            "depends_on": ["[基建] 后端核心骨架", "[基建] 前端核心骨架"],
            "design_refs": ["docs/design/tech-stack.md"],
            "target_files": ["scripts/dev.sh", "scripts/start.sh", "scripts/stop.sh"],
            "description": (
                "创建前后端开发环境的一键启动和停止脚本。"
                "先用 Read 阅读 docs/design/tech-stack.md 获取前后端技术栈信息。\n"
                "创建以下脚本：\n"
                "1. scripts/start.sh — 后台启动后端（mvn spring-boot:run）和前端（npm run dev）\n"
                "2. scripts/stop.sh — 读取 .backend.pid 和 .frontend.pid 停止\n"
                "3. scripts/dev.sh — 前台运行模式\n"
                "脚本要求：使用 bash，头部加 #!/usr/bin/env bash + set -euo pipefail。"
            ),
            "_is_scaffolding": True,
        },
        "security": {
            "name": "[基建] 安全基础设施与中间件",
            "role_key": "backend_senior",
            "depends_on": ["[基建] 后端核心骨架", "[基建] API 路由框架与工具"],
            "design_refs": ["docs/design/tech-stack.md", "docs/design/architecture.md", "docs/design/api-list.md"],
            "target_files": [
                "src/main/java/com/app/security/",
                "src/main/java/com/app/security/AuthFilter.java",
                "src/main/java/com/app/security/SecurityConfig.java",
                ".env.example",
            ],
            "description": (
                "创建安全基础设施。"
                "先用 Read 阅读 docs/design/tech-stack.md 和 docs/design/api-list.md。"
                f"{build_security_hint(ts)}"
                "日志和 API 响应中 API Key 必须脱敏显示。"
            ),
            "_is_scaffolding": True,
        },
        "test_infra": {
            "name": "[基建] 测试基础设施与配置",
            "role_key": "backend_dev",
            "depends_on": ["[基建] 后端核心骨架"],
            "design_refs": ["docs/design/tech-stack.md", "docs/design/api-list.md"],
            "target_files": [
                "src/test/java/com/app/",
                "src/test/resources/application-test.yml",
                "pom.xml",
            ],
            "description": (
                "配置测试基础设施。"
                "先用 Read 阅读 docs/design/tech-stack.md。"
                "创建：src/test/java/ 目录结构、测试用 application-test.yml（使用 H2 内存数据库）、"
                "在 pom.xml 中添加 JUnit 5、Mockito、Spring Boot Test 依赖。"
                "确保 mvn test 可以正常运行。"
            ),
            "_is_scaffolding": True,
        },
        "frontend_core": _build_frontend_core_template(ts),
        "frontend_routing": _build_frontend_routing_template(ts),
    }


# ── Python 模板（保持原有行为） ────────────────────────────

def _build_python_templates(ts: TechStack) -> dict[str, dict]:
    return {
        "backend_core": {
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
        },
        "backend_db": {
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
        },
        "backend_api": {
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
        },
        "deploy": {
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
        },
        "dev_scripts": {
            "name": "[基建] 开发环境启动/停止脚本",
            "role_key": "backend_senior",
            "depends_on": ["[基建] 后端核心骨架", "[基建] 前端核心骨架"],
            "design_refs": ["docs/design/tech-stack.md"],
            "target_files": ["scripts/dev.sh", "scripts/start.sh", "scripts/stop.sh"],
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
                "2. scripts/stop.sh — 读取 PID 文件停止\n"
                "3. scripts/dev.sh — 前台运行模式\n"
                "脚本要求：使用 bash，头部加 #!/usr/bin/env bash + set -euo pipefail。"
            ),
            "_is_scaffolding": True,
        },
        "security": {
            "name": "[基建] 安全基础设施与中间件",
            "role_key": "backend_senior",
            "depends_on": ["[基建] 后端核心骨架", "[基建] API 路由框架与工具"],
            "design_refs": ["docs/design/tech-stack.md", "docs/design/architecture.md", "docs/design/api-list.md"],
            "target_files": ["app/security/__init__.py", "app/security/auth.py", "app/security/dependencies.py", ".env.example"],
            "description": (
                "创建安全基础设施。"
                "先用 Read 阅读 docs/design/tech-stack.md 和 docs/design/api-list.md。"
                "创建：security/ 目录，包含认证模块（auth.py，API Key 或 JWT 认证，支持可选认证）、"
                "依赖注入（dependencies.py，get_current_user 等 FastAPI Depends 工具）、"
                "CORS 配置（在 FastAPI app 初始化中配置，仅允许配置的 origin，不要用 '*'）、"
                "输入校验（确保所有 API 路由参数使用 Pydantic model 验证，不直接使用 dict）、"
                "密钥管理（.env.example 列出所有需要的环境变量，不包含真实密钥值，必须包含 VITE_API_KEY 供前端使用）。"
                "日志和 API 响应中 API Key 必须脱敏显示为 sk-***...***。\n"
                "【关键】config.py 中的 Settings(BaseSettings) 必须设置 extra='ignore'，"
                "否则前端 VITE_* 环境变量会导致后端启动崩溃。"
                "CORS_ORIGINS 必须包含 http://localhost:5173（前端默认 dev 端口）。"
            ),
            "_is_scaffolding": True,
        },
        "test_infra": {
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
        },
        "frontend_core": _build_frontend_core_template(ts),
        "frontend_routing": _build_frontend_routing_template(ts),
    }


# ── Go 模板 ──────────────────────────────────────────────

def _build_go_templates(ts: TechStack) -> dict[str, dict]:
    return {
        "backend_core": {
            "name": "[基建] 后端核心骨架",
            "role_key": "backend_senior",
            "depends_on": [],
            "design_refs": ["docs/design/tech-stack.md", "docs/design/architecture.md"],
            "target_files": ["go.mod", "main.go", "config.yaml", ".env.example", ".gitignore"],
            "description": (
                "搭建 Go 后端项目核心骨架文件。"
                "先用 Read 阅读 docs/design/tech-stack.md 和 docs/design/architecture.md。"
                "创建：Go module 配置（go.mod）、项目入口（main.go，含 Gin router 初始化）、"
                "配置文件（config.yaml，含服务端口、数据库连接等）、"
                "健康检查端点（/api/health，返回 {\"status\": \"ok\"}）。"
                "同时创建：.env.example、.gitignore（Go 标准：bin/、*.exe、.env 等）。"
                "只创建这些核心文件，不实现业务逻辑。"
            ),
            "_is_scaffolding": True,
        },
        "backend_db": {
            "name": "[基建] 数据库模型与连接",
            "role_key": "backend_senior",
            "depends_on": ["[基建] 后端核心骨架"],
            "design_refs": ["docs/design/tech-stack.md", "docs/design/database.md"],
            "target_files": ["internal/database.go", "internal/model/"],
            "description": (
                "搭建数据库基础设施。"
                "先用 Read 阅读 docs/design/database.md 获取所有表结构设计。"
                "创建：数据库连接模块（database.go，含连接池）、"
                "GORM 模型基类和所有实体模型（internal/model/ 目录下）。"
                "必须为设计文档中的每张表都创建对应的 struct，字段名和类型严格匹配。"
            ),
            "_is_scaffolding": True,
        },
        "backend_api": {
            "name": "[基建] API 路由框架与工具",
            "role_key": "backend_senior",
            "depends_on": ["[基建] 后端核心骨架"],
            "design_refs": ["docs/design/tech-stack.md", "docs/design/api-protocol.md"],
            "target_files": ["internal/handler/", "internal/middleware/", "internal/dto/"],
            "description": (
                "搭建 API 基础设施。"
                "先用 Read 阅读 docs/design/api-protocol.md 获取接口规范。"
                "创建：handler 目录、middleware 目录（含 CORS、认证中间件）、"
                "DTO 目录（含统一响应格式）、路由注册。"
                "只创建框架不实现具体 handler。"
            ),
            "_is_scaffolding": True,
        },
        "deploy": {
            "name": "[基建] 第三方服务启动脚本",
            "role_key": "backend_senior",
            "depends_on": ["[基建] 后端核心骨架", "[基建] 数据库模型与连接"],
            "design_refs": ["docs/design/tech-stack.md", "docs/design/database.md"],
            "target_files": ["docker-compose.yml", "scripts/start_services.sh"],
            "description": (
                "创建第三方服务（PostgreSQL、Redis）的 docker-compose 配置和启动脚本。"
                "先用 Read 阅读 docs/design/tech-stack.md 和 docs/design/database.md 获取技术栈信息。"
                "创建：docker-compose.yml（PostgreSQL + Redis）和启动脚本。"
                "不需要创建 Dockerfile、不需要 Nginx/SSL 配置。"
            ),
            "_is_scaffolding": True,
        },
        "dev_scripts": {
            "name": "[基建] 开发环境启动/停止脚本",
            "role_key": "backend_senior",
            "depends_on": ["[基建] 后端核心骨架", "[基建] 前端核心骨架"],
            "design_refs": ["docs/design/tech-stack.md"],
            "target_files": ["scripts/dev.sh", "scripts/start.sh", "scripts/stop.sh"],
            "description": (
                "创建前后端开发环境的一键启动和停止脚本。"
                "先用 Read 阅读 docs/design/tech-stack.md 获取前后端技术栈信息。\n"
                "创建：start.sh（go run main.go 后台 + npm run dev）、stop.sh、dev.sh。"
                "脚本要求：使用 bash，头部加 #!/usr/bin/env bash + set -euo pipefail。"
            ),
            "_is_scaffolding": True,
        },
        "security": {
            "name": "[基建] 安全基础设施与中间件",
            "role_key": "backend_senior",
            "depends_on": ["[基建] 后端核心骨架", "[基建] API 路由框架与工具"],
            "design_refs": ["docs/design/tech-stack.md", "docs/design/architecture.md", "docs/design/api-list.md"],
            "target_files": ["internal/middleware/auth.go", "internal/middleware/cors.go", ".env.example"],
            "description": (
                "创建安全基础设施。"
                "先用 Read 阅读 docs/design/tech-stack.md 和 docs/design/api-list.md。"
                f"{build_security_hint(ts)}"
                "日志和 API 响应中 API Key 必须脱敏显示。"
            ),
            "_is_scaffolding": True,
        },
        "test_infra": {
            "name": "[基建] 测试基础设施与配置",
            "role_key": "backend_dev",
            "depends_on": ["[基建] 后端核心骨架"],
            "design_refs": ["docs/design/tech-stack.md", "docs/design/api-list.md"],
            "target_files": ["internal/model/model_test.go", "internal/handler/handler_test.go"],
            "description": (
                "配置测试基础设施。"
                "先用 Read 阅读 docs/design/tech-stack.md。"
                "创建：*_test.go 文件模板、测试辅助函数。"
                "确保 go test ./... 可以正常运行。"
            ),
            "_is_scaffolding": True,
        },
        "frontend_core": _build_frontend_core_template(ts),
        "frontend_routing": _build_frontend_routing_template(ts),
    }


# ── TypeScript 模板 ────────────────────────────────────────

def _build_ts_templates(ts: TechStack) -> dict[str, dict]:
    return {
        "backend_core": {
            "name": "[基建] 后端核心骨架",
            "role_key": "backend_senior",
            "depends_on": [],
            "design_refs": ["docs/design/tech-stack.md", "docs/design/architecture.md"],
            "target_files": ["package.json", "src/index.ts", "tsconfig.json", ".env.example", ".gitignore"],
            "description": (
                "搭建 TypeScript 后端项目核心骨架文件。"
                "先用 Read 阅读 docs/design/tech-stack.md 和 docs/design/architecture.md。"
                "创建：package.json（含 Express/NestJS 依赖）、入口文件（src/index.ts）、"
                "TypeScript 配置（tsconfig.json）、健康检查端点（/api/health）。"
                "同时创建：.env.example、.gitignore（node_modules、dist、.env 等）。"
                "只创建这些核心文件，不实现业务逻辑。"
            ),
            "_is_scaffolding": True,
        },
        "backend_db": {
            "name": "[基建] 数据库模型与连接",
            "role_key": "backend_senior",
            "depends_on": ["[基建] 后端核心骨架"],
            "design_refs": ["docs/design/tech-stack.md", "docs/design/database.md"],
            "target_files": ["src/database.ts", "src/models/"],
            "description": (
                "搭建数据库基础设施。"
                "先用 Read 阅读 docs/design/database.md 获取所有表结构设计。"
                "创建：数据库连接模块（database.ts）、Prisma schema 或 TypeORM 实体。"
                "必须为设计文档中的每张表都创建对应的模型，字段名和类型严格匹配。"
            ),
            "_is_scaffolding": True,
        },
        "backend_api": {
            "name": "[基建] API 路由框架与工具",
            "role_key": "backend_senior",
            "depends_on": ["[基建] 后端核心骨架"],
            "design_refs": ["docs/design/tech-stack.md", "docs/design/api-protocol.md"],
            "target_files": ["src/routes/", "src/controllers/", "src/dto/"],
            "description": (
                "搭建 API 基础设施。"
                "先用 Read 阅读 docs/design/api-protocol.md 获取接口规范。"
                "创建：路由目录（routes/）、控制器目录（controllers/）、"
                "DTO 目录（含统一响应格式）、中间件目录。"
                "只创建框架不实现具体路由。"
            ),
            "_is_scaffolding": True,
        },
        "deploy": {
            "name": "[基建] 第三方服务启动脚本",
            "role_key": "backend_senior",
            "depends_on": ["[基建] 后端核心骨架", "[基建] 数据库模型与连接"],
            "design_refs": ["docs/design/tech-stack.md", "docs/design/database.md"],
            "target_files": ["docker-compose.yml", "scripts/start_services.sh"],
            "description": (
                "创建第三方服务（PostgreSQL、Redis）的 docker-compose 配置和启动脚本。"
                "先用 Read 阅读 docs/design/tech-stack.md 和 docs/design/database.md。"
                "创建：docker-compose.yml（PostgreSQL + Redis）和启动脚本。"
                "不需要创建 Dockerfile、不需要 Nginx/SSL 配置。"
            ),
            "_is_scaffolding": True,
        },
        "dev_scripts": {
            "name": "[基建] 开发环境启动/停止脚本",
            "role_key": "backend_senior",
            "depends_on": ["[基建] 后端核心骨架", "[基建] 前端核心骨架"],
            "design_refs": ["docs/design/tech-stack.md"],
            "target_files": ["scripts/dev.sh", "scripts/start.sh", "scripts/stop.sh"],
            "description": (
                "创建前后端开发环境的一键启动和停止脚本。"
                "先用 Read 阅读 docs/design/tech-stack.md 获取前后端技术栈信息。\n"
                "创建：start.sh（npm run dev 后台 + 前端 npm run dev）、stop.sh、dev.sh。"
                "脚本要求：使用 bash，头部加 #!/usr/bin/env bash + set -euo pipefail。"
            ),
            "_is_scaffolding": True,
        },
        "security": {
            "name": "[基建] 安全基础设施与中间件",
            "role_key": "backend_senior",
            "depends_on": ["[基建] 后端核心骨架", "[基建] API 路由框架与工具"],
            "design_refs": ["docs/design/tech-stack.md", "docs/design/architecture.md", "docs/design/api-list.md"],
            "target_files": ["src/middleware/auth.ts", "src/middleware/cors.ts", ".env.example"],
            "description": (
                "创建安全基础设施。"
                "先用 Read 阅读 docs/design/tech-stack.md 和 docs/design/api-list.md。"
                f"{build_security_hint(ts)}"
                "日志和 API 响应中 API Key 必须脱敏显示。"
            ),
            "_is_scaffolding": True,
        },
        "test_infra": {
            "name": "[基建] 测试基础设施与配置",
            "role_key": "backend_dev",
            "depends_on": ["[基建] 后端核心骨架"],
            "design_refs": ["docs/design/tech-stack.md", "docs/design/api-list.md"],
            "target_files": ["jest.config.ts", "src/__tests__/"],
            "description": (
                "配置测试基础设施。"
                "先用 Read 阅读 docs/design/tech-stack.md。"
                "创建：jest.config.ts 或 vitest.config.ts、src/__tests__/ 目录、测试辅助函数。"
                "确保 npm test 可以正常运行。"
            ),
            "_is_scaffolding": True,
        },
        "frontend_core": _build_frontend_core_template(ts),
        "frontend_routing": _build_frontend_routing_template(ts),
    }


# ── 前端模板（各后端共用） ────────────────────────────────

def _build_frontend_core_template(ts: TechStack) -> dict:
    fw = (ts.frontend_framework or "react").lower()
    if "vue" in fw:
        entry = "src/main.ts"
        root_component = "src/App.vue"
        eslint_file = "eslint.config.js"
    else:
        entry = "src/main.tsx"
        root_component = "src/App.tsx"
        eslint_file = "eslint.config.js"

    return {
        "name": "[基建] 前端核心骨架",
        "role_key": "frontend_senior",
        "depends_on": [],
        "design_refs": ["docs/design/tech-stack.md", "docs/design/architecture.md"],
        "target_files": ["package.json", "vite.config.ts", entry, root_component, "src/types/index.ts", eslint_file, ".gitignore"],
        "description": (
            "搭建前端项目核心骨架文件。"
            "先用 Read 阅读 docs/design/tech-stack.md 和 docs/design/architecture.md。"
            f"创建：package.json（含 {'Vue' if 'vue' in fw else 'React'} 依赖声明）、"
            "构建配置（vite.config.ts）、入口文件、根组件、全局类型定义（types/）。"
            f"同时创建：{eslint_file}（ESLint 配置）、"
            "前端 .gitignore（node_modules、dist、.env 等）。"
            "只创建这些核心文件，不实现具体页面。"
        ),
        "_is_scaffolding": True,
    }


def _build_frontend_routing_template(ts: TechStack) -> dict:
    return {
        "name": "[基建] 前端路由与状态管理",
        "role_key": "frontend_senior",
        "depends_on": ["[基建] 前端核心骨架"],
        "design_refs": ["docs/design/tech-stack.md", "docs/design/architecture.md", "docs/design/api-list.md"],
        "target_files": ["src/router.ts", "src/views/", "src/stores/", "src/api/client.ts"],
        "description": (
            "搭建前端路由和状态管理基础设施。"
            "先用 Read 阅读 docs/design/architecture.md 和 docs/design/api-list.md。"
            "创建：路由配置（router.ts，含所有页面路由定义）、"
            "页面目录（views/，每个路由对应一个空页面组件）、"
            "状态管理（stores/，Pinia 或 Zustand）、"
            "API 客户端（api/client.ts，基于 axios 或 fetch，含 baseURL 配置和请求/响应拦截器）。"
            "只创建框架，不实现具体页面内容和 API 调用。"
        ),
        "_is_scaffolding": True,
    }
