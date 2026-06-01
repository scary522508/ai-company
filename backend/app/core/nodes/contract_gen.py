"""契约生成节点 — 基于 DESIGN.md 生成 OpenAPI 3.0 规范 + 测试计划

在 decomposer 和 dispatcher 之间执行，产出：
1. docs/design/openapi.yaml — 完整的 OpenAPI 3.0 规范
2. docs/design/test-plan.md — 每个端点的测试用例清单

这两个文件作为前后端开发的唯一契约来源。
"""

import os
import re
import logging

from app.core.claude_runner import run_claude_task
from app.core.state import CompanyState

logger = logging.getLogger(__name__)


async def contract_gen_node(state: CompanyState) -> CompanyState:
    """契约生成节点：从设计文档生成 OpenAPI 规范和测试计划。"""
    workdir = state.get("workdir", "")
    if not workdir:
        logger.warning("[CONTRACT_GEN] 无工作目录，跳过契约生成")
        state["stage"] = "contracting"
        return state

    design_path = os.path.join(workdir, "DESIGN.md")
    if not os.path.exists(design_path):
        logger.warning("[CONTRACT_GEN] DESIGN.md 不存在，跳过契约生成")
        state["stage"] = "contracting"
        return state

    state["stage"] = "contracting"

    # 第一步：生成 OpenAPI 3.0 规范
    logger.info("[CONTRACT_GEN] 第一步: 生成 OpenAPI 3.0 规范...")
    openapi_content = await _generate_openapi_spec(workdir)
    openapi_path = _save_file(openapi_content, workdir, "openapi.yaml")
    if openapi_path:
        state["openapi_path"] = openapi_path
        logger.info(f"[CONTRACT_GEN] openapi.yaml 已生成: {openapi_path}")

    # 第二步：生成测试计划
    logger.info("[CONTRACT_GEN] 第二步: 生成测试计划...")
    test_plan_content = await _generate_test_plan(workdir)
    test_plan_path = _save_file(test_plan_content, workdir, "test-plan.md")
    if test_plan_path:
        state["test_plan_path"] = test_plan_path
        logger.info(f"[CONTRACT_GEN] test-plan.md 已生成: {test_plan_path}")

    # 第三步：基于 OpenAPI spec 更新 manifest
    if openapi_content:
        await _update_manifest_from_openapi(openapi_content, state, workdir)

    logger.info("[CONTRACT_GEN] 契约生成完成")
    return state


# ── OpenAPI 3.0 规范生成 ──────────────────────────────────────

_OPENAPI_PROMPT = """你是一个 API 架构师，负责基于系统设计文档生成完整的 OpenAPI 3.0 规范。

先用 Read 工具读取以下文件：
- DESIGN.md — 系统设计文档
- docs/design/database.md — 数据库设计
- docs/design/api-list.md — API 接口清单（如果有）
- docs/design/tech-stack.md — 技术栈信息

## 输出要求

生成完整的 OpenAPI 3.0 YAML 规范，写入 docs/design/openapi.yaml。要求：

### 结构
```yaml
openapi: "3.0.3"
info:
  title: "<项目名称>"
  version: "1.0.0"
  description: "<项目描述>"
servers:
  - url: http://localhost:8000
    description: "开发服务器"
tags:
  - name: "<模块名>"
    description: "<模块描述>"
paths:
  /api/v1/<resource>:
    get:
      tags: ["<模块名>"]
      summary: "<摘要>"
      operationId: "<操作ID>"
      parameters: [...]
      responses:
        "200":
          description: "成功"
          content:
            application/json:
              schema:
                $ref: "#/components/schemas/XxxResponse"
    post:
      ...
components:
  schemas:
    XxxResponse:
      type: object
      properties:
        id:
          type: integer
          description: "主键"
        ...
  securitySchemes:
    BearerAuth:
      type: http
      scheme: bearer
      bearerFormat: JWT
```

### 规则
1. **所有 API 路径必须与 api-list.md 或设计文档中的定义完全一致**
2. **每个 Schema 的字段名必须与数据库设计的字段名一致**（snake_case）
3. **每个端点都要定义完整的 request body schema 和 response schema**
4. **分页接口统一使用**: `page` (int, default=1), `page_size` (int, default=20), 返回 `total`, `items`
5. **错误响应统一格式**: `{"detail": "错误描述", "error_code": "ERROR_CODE"}`
6. **认证接口**: 登录返回 access_token, 刷新返回新的 access_token
7. **CRUD 完整性**: 每个资源至少有 GET(list)、GET(detail)、POST(create)、PUT(update)、DELETE 五个端点
8. **写入文件**: 用 Write 工具将完整的 YAML 内容写入 docs/design/openapi.yaml

只输出 YAML 内容到文件中，不要输出其他解释文字。"""


async def _generate_openapi_spec(workdir: str) -> str:
    """用 LLM 生成 OpenAPI 3.0 规范。"""
    result = await run_claude_task(
        _OPENAPI_PROMPT,
        workdir,
        task_name="OpenAPI规范生成",
        max_turns=30,
        tools="Read,Write,Glob,Grep",
        model="sonnet",
        max_budget_usd=2.0,
        timeout=1200,
    )

    if result.get("is_error", False):
        logger.error(f"[CONTRACT_GEN] OpenAPI 生成失败: {result['result'][:200]}")
        return ""

    logger.info(f"[CONTRACT_GEN] OpenAPI 生成成功，耗费 ${result.get('cost_usd', 0):.4f}")

    # 尝试读取生成的文件
    openapi_path = os.path.join(workdir, "docs", "design", "openapi.yaml")
    if os.path.exists(openapi_path):
        with open(openapi_path, "r", encoding="utf-8") as f:
            return f.read()

    return ""


# ── 测试计划生成 ──────────────────────────────────────────────

_TEST_PLAN_PROMPT = """你是一个 QA 架构师，负责基于 OpenAPI 规范生成测试计划。

先用 Read 工具读取以下文件：
- docs/design/openapi.yaml — OpenAPI 3.0 规范
- DESIGN.md — 系统设计文档
- docs/design/database.md — 数据库设计（如果存在）

## 输出要求

生成完整的测试计划 Markdown 文档，写入 docs/design/test-plan.md。

### 文档结构要求

1. **测试概述**: 测试范围、环境要求（PostgreSQL、Redis 端口）、测试数据准备策略
2. **接口测试用例**: 按 OpenAPI 中的 tags/模块分组，每个端点至少 3 个用例：
   - 正常流程（正确参数 → 期望状态码 + 响应结构）
   - 参数校验（缺少必填字段、类型错误 → 422）
   - 边界条件（超长字段、超出范围的数值 → 422 或 400）
3. **写操作额外用例**: POST/PUT/DELETE 增加：
   - 权限校验（未登录 → 401，无权限 → 403）
   - 业务规则（唯一性约束、状态转换、关联数据存在性）
4. **认证测试**: 登录成功/失败、token 过期、token 刷新、无效 token
5. **分页测试**: 空结果集、单页、跨页、page/page_size 边界值
6. **集成测试场景**: 2-3 个跨模块端到端流程
7. **测试数据**: 初始数据集定义、测试用户/角色、清理策略

### 规则
- 测试用例格式: `- **[正常/异常/边界]**: 操作 → 期望结果`
- 所有 API 路径必须与 openapi.yaml 完全一致
- 用 Write 工具将完整内容写入 docs/design/test-plan.md"""


async def _generate_test_plan(workdir: str) -> str:
    """用 LLM 生成测试计划。"""
    # 检查 openapi.yaml 是否已存在，决定使用哪个 prompt
    openapi_path = os.path.join(workdir, "docs", "design", "openapi.yaml")
    if not os.path.exists(openapi_path):
        logger.warning("[CONTRACT_GEN] openapi.yaml 不存在，降级为基础测试计划")
        # 降级：基于 DESIGN.md 直接生成
        test_prompt = """你是一个 QA 架构师。先用 Read 读取 DESIGN.md 和 docs/design/ 目录下所有文件。
基于设计文档生成测试计划，写入 docs/design/test-plan.md。
按模块列出每个端点的测试用例（至少正常/异常/边界各一个），加上集成测试场景和测试数据准备。"""
    else:
        test_prompt = _TEST_PLAN_PROMPT

    result = await run_claude_task(
        test_prompt,
        workdir,
        task_name="测试计划生成",
        max_turns=25,
        tools="Read,Write,Glob",
        model="sonnet",
        max_budget_usd=1.5,
        timeout=900,
    )

    if result.get("is_error", False):
        logger.error(f"[CONTRACT_GEN] 测试计划生成失败: {result['result'][:200]}")
        return ""

    logger.info(f"[CONTRACT_GEN] 测试计划生成成功，耗费 ${result.get('cost_usd', 0):.4f}")

    test_plan_path = os.path.join(workdir, "docs", "design", "test-plan.md")
    if os.path.exists(test_plan_path):
        with open(test_plan_path, "r", encoding="utf-8") as f:
            return f.read()

    return ""


# ── 基于 OpenAPI 更新 manifest ──────────────────────────────────────

async def _update_manifest_from_openapi(
    openapi_content: str, state: CompanyState, workdir: str
) -> None:
    """从生成的 OpenAPI spec 补充 manifest 的 API 端点信息。"""
    try:
        import yaml
        from app.core.contract.manifest import save_manifest, load_manifest

        spec = yaml.safe_load(openapi_content)
        if not spec or "paths" not in spec:
            logger.warning("[CONTRACT_GEN] OpenAPI spec 无 paths 节，跳过 manifest 更新")
            return

        # 加载已有 manifest
        manifest = load_manifest(workdir)
        if manifest is None:
            from app.core.contract.manifest import Manifest, NamingConventions
            manifest = Manifest(
                version="1.0",
                project_id=str(state.get("company_id", "")),
            )

        # 提取 schemas 中的字段作为实体补充
        schemas = spec.get("components", {}).get("schemas", {})
        for schema_name, schema_def in schemas.items():
            # 跳过 Request/Response 包装类，只提取实体类
            if any(kw in schema_name for kw in ("Request", "Response", "List", "Paginated")):
                continue

            properties = schema_def.get("properties", {})
            if not properties:
                continue

            from app.core.contract.manifest import EntityDef, FieldDef

            # 生成表名: BountyTask -> bounty_tasks
            snake = re.sub(r'(?<!^)(?=[A-Z])', '_', schema_name).lower()
            table_name = snake + "s" if not snake.endswith("s") else snake

            fields = {}
            for field_name, field_def in properties.items():
                field_type = _map_openapi_type(field_def)
                fields[field_name] = FieldDef(
                    name=field_name,
                    type=field_type,
                    description=field_def.get("description", ""),
                    nullable=field_name not in schema_def.get("required", []),
                )

            if schema_name not in manifest.entities:
                manifest.entities[schema_name] = EntityDef(
                    name=schema_name,
                    table=table_name,
                    fields=fields,
                )
                logger.info(f"[CONTRACT_GEN] manifest 补充实体: {schema_name} ({len(fields)} 字段)")

        # 提取 API 端点
        from app.core.contract.manifest import ApiEndpointDef

        api_paths = set()
        for path, path_def in spec.get("paths", {}).items():
            for method in ("get", "post", "put", "delete", "patch"):
                if method not in path_def:
                    continue
                op_def = path_def[method]
                ep_key = f"{method.upper()} {path}"
                if ep_key not in api_paths:
                    api_paths.add(ep_key)
                    # 检查是否已存在
                    existing = [
                        ep for ep in manifest.api_endpoints
                        if ep.method == method.upper() and ep.path == path
                    ]
                    if not existing:
                        manifest.api_endpoints.append(ApiEndpointDef(
                            method=method.upper(),
                            path=path,
                            description=op_def.get("summary", ""),
                            response_notes="见 openapi.yaml",
                        ))

        save_manifest(manifest, workdir)
        logger.info(
            f"[CONTRACT_GEN] manifest 更新完成: "
            f"{len(manifest.entities)} 实体, {len(manifest.api_endpoints)} 端点"
        )

    except Exception as e:
        logger.warning(f"[CONTRACT_GEN] manifest 更新失败（不影响主流程）: {e}")


def _map_openapi_type(field_def: dict) -> str:
    """将 OpenAPI 类型映射为 manifest 逻辑类型。"""
    schema_type = field_def.get("type", "string")
    fmt = field_def.get("format", "")

    mapping = {
        ("integer", "int32"): "integer",
        ("integer", "int64"): "integer",
        ("number", "float"): "float",
        ("number", "double"): "float",
        ("string", "date-time"): "datetime",
        ("string", "date"): "date",
        ("string", "email"): "string",
        ("string", "uuid"): "uuid",
        ("boolean", ""): "boolean",
        ("array", ""): "json",
        ("object", ""): "json",
        ("string", ""): "string",
        ("integer", ""): "integer",
        ("number", ""): "float",
    }

    return mapping.get((schema_type, fmt), schema_type)


# ── 工具函数 ──────────────────────────────────────────────


def _save_file(content: str, workdir: str, filename: str) -> str:
    """将内容保存到 docs/design/ 目录，返回文件路径。"""
    if not content:
        return ""

    design_dir = os.path.join(workdir, "docs", "design")
    os.makedirs(design_dir, exist_ok=True)
    path = os.path.join(design_dir, filename)

    with open(path, "w", encoding="utf-8") as f:
        f.write(content)

    logger.info(f"[CONTRACT_GEN] 文件已保存: {path} ({len(content)} 字符)")
    return path
