"""契约 Manifest — 项目唯一真实源定义

从 DESIGN.md 中提取数据库表、API 端点等结构化信息，
生成 manifest.yaml 供 executor/checker 使用。
"""

import os
import re
import logging
from dataclasses import dataclass, field
from typing import Any

import yaml

logger = logging.getLogger(__name__)


# ── 数据类 ──────────────────────────────────────────────


@dataclass
class FieldDef:
    name: str
    type: str
    primary_key: bool = False
    auto_generate: bool = False
    max_length: int | None = None
    unique: bool = False
    nullable: bool = True
    default: str | None = None
    sensitive: bool = False
    foreign_key: str | None = None
    description: str = ""
    values: list[str] | None = None  # enum 专用
    precision: int | None = None  # decimal 专用
    scale: int | None = None


@dataclass
class EntityDef:
    name: str
    table: str = ""
    description: str = ""
    fields: dict[str, FieldDef] = field(default_factory=dict)
    indexes: list[dict] = field(default_factory=list)


@dataclass
class ApiEndpointDef:
    method: str
    path: str
    description: str = ""
    request_params: dict[str, str] = field(default_factory=dict)
    response_notes: str = ""


@dataclass
class NamingConventions:
    field_style: str = "snake_case"
    class_style: str = "PascalCase"
    function_style: str = "snake_case"
    api_path_style: str = "kebab-case"
    table_style: str = "snake_case"
    file_style: str = "snake_case"
    field_mapping: dict[str, str] | None = None  # {"backend": "snake_case", "frontend": "camelCase"}
    auto_transform: bool = False


@dataclass
class Manifest:
    version: str = "1.0"
    project_id: str = ""
    naming_conventions: NamingConventions = field(default_factory=NamingConventions)
    entities: dict[str, EntityDef] = field(default_factory=dict)
    api_endpoints: list[ApiEndpointDef] = field(default_factory=list)

    # ── 查询接口 ──

    def get_entity(self, name: str) -> EntityDef | None:
        return self.entities.get(name)

    def get_entity_fields(self, name: str) -> dict[str, FieldDef]:
        entity = self.entities.get(name)
        return entity.fields if entity else {}

    def get_all_field_names(self) -> set[str]:
        names: set[str] = set()
        for entity in self.entities.values():
            names.update(entity.fields.keys())
        return names

    def get_api_endpoints(self) -> list[ApiEndpointDef]:
        return self.api_endpoints

    def get_endpoints_by_method(self, method: str) -> list[ApiEndpointDef]:
        return [ep for ep in self.api_endpoints if ep.method.upper() == method.upper()]

    def get_entity_names(self) -> list[str]:
        return list(self.entities.keys())

    # ── 按 task 过滤契约片段（注入 executor prompt）──

    def get_snippet_for_task(self, task: dict) -> str:
        role = task.get("role_key", "")
        description = task.get("description", "").lower()
        parts: list[str] = []

        # 命名约定（所有任务都需要）
        nc = self.naming_conventions
        naming_text = (
            f"- 字段命名: {nc.field_style}\n"
            f"- 类命名: {nc.class_style}\n"
            f"- 函数命名: {nc.function_style}\n"
            f"- API 路径: {nc.api_path_style}\n"
        )
        if nc.field_mapping:
            mapping_text = ", ".join(f"{k}={v}" for k, v in nc.field_mapping.items())
            naming_text += f"- 前后端字段映射: {mapping_text}\n"
        parts.append(f"## 命名约定\n{naming_text}")

        # 后端 / architect 任务注入所有实体定义
        is_backend = any(k in role for k in ("backend", "architect", "full_stack", "dba"))
        is_frontend = any(k in role for k in ("frontend", "vue", "react", "ui"))
        is_qa = "qa" in role or "test" in role

        if is_backend or is_qa or not (is_frontend):
            if self.entities:
                parts.append("## 数据实体定义（禁止自行发明字段名）")
                for name, entity in self.entities.items():
                    parts.append(_format_entity(name, entity))

        # 按 description 关键词注入相关实体
        for entity_name, entity in self.entities.items():
            keywords = [entity_name.lower(), entity.table.lower()]
            for fld in entity.fields.values():
                keywords.append(fld.name.lower())
            for kw in keywords:
                if len(kw) > 3 and kw in description:
                    parts.append(f"## 关联实体: {entity_name}")
                    parts.append(_format_entity(entity_name, entity))
                    break

        # API 端点（前后端 + QA）
        if self.api_endpoints:
            relevant_eps = self._filter_endpoints_by_task(task)
            if relevant_eps:
                parts.append("## API 接口契约（前端调用路径必须与此一致）")
                for ep in relevant_eps:
                    parts.append(f"- **{ep.method} {ep.path}**: {ep.description}")
                    if ep.request_params:
                        for pname, ptype in ep.request_params.items():
                            parts.append(f"  - 参数 `{pname}`: {ptype}")
                    if ep.response_notes:
                        parts.append(f"  - 响应: {ep.response_notes}")

        return "\n\n".join(parts) if parts else ""

    def _filter_endpoints_by_task(self, task: dict) -> list[ApiEndpointDef]:
        desc = task.get("description", "").lower()
        if not desc:
            return self.api_endpoints
        return [
            ep for ep in self.api_endpoints
            if any(word in desc for word in ep.path.split("/"))
            or any(word in desc for word in ep.description.lower().split())
        ]

    # ── YAML 序列化 ──

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"version": self.version, "project_id": self.project_id}

        # naming
        nc = self.naming_conventions
        d["naming_conventions"] = {
            "field_style": nc.field_style,
            "class_style": nc.class_style,
            "function_style": nc.function_style,
            "api_path_style": nc.api_path_style,
            "table_style": nc.table_style,
        }
        if nc.field_mapping:
            d["naming_conventions"]["field_mapping"] = nc.field_mapping

        # entities
        d["entities"] = {}
        for ename, entity in self.entities.items():
            ed: dict[str, Any] = {
                "table": entity.table,
                "description": entity.description,
                "fields": {},
            }
            for fname, fdef in entity.fields.items():
                fd: dict[str, Any] = {"type": fdef.type}
                if fdef.primary_key:
                    fd["primary_key"] = True
                if fdef.auto_generate:
                    fd["auto_generate"] = True
                if fdef.max_length:
                    fd["max_length"] = fdef.max_length
                if not fdef.nullable:
                    fd["nullable"] = False
                if fdef.unique:
                    fd["unique"] = True
                if fdef.default:
                    fd["default"] = fdef.default
                if fdef.values:
                    fd["values"] = fdef.values
                if fdef.description:
                    fd["description"] = fdef.description
                ed["fields"][fname] = fd
            if entity.indexes:
                ed["indexes"] = entity.indexes
            d["entities"][ename] = ed

        # api endpoints
        d["api"] = {
            "endpoints": [
                {
                    "method": ep.method,
                    "path": ep.path,
                    "description": ep.description,
                    "request_params": ep.request_params,
                    "response_notes": ep.response_notes,
                }
                for ep in self.api_endpoints
            ]
        }

        return d


# ── 格式化工具 ──────────────────────────────────────────────


def _format_entity(name: str, entity: EntityDef) -> str:
    lines = [f"### {name} (表: `{entity.table}`)"]
    lines.append("| 字段名 | 类型 | 约束 | 说明 |")
    lines.append("|--------|------|------|------|")
    for fname, fdef in entity.fields.items():
        constraints = []
        if fdef.primary_key:
            constraints.append("PK")
        if fdef.auto_generate:
            constraints.append("AUTO")
        if not fdef.nullable:
            constraints.append("NOT NULL")
        if fdef.unique:
            constraints.append("UNIQUE")
        if fdef.default:
            constraints.append(f"DEFAULT {fdef.default}")
        if fdef.values:
            constraints.append(f"ENUM({','.join(fdef.values)})")
        constraint_str = ", ".join(constraints) if constraints else "NULL"
        lines.append(f"| {fname} | {fdef.type} | {constraint_str} | {fdef.description} |")
    return "\n".join(lines)


# ── 从 DESIGN.md 提取 ──────────────────────────────────────────────

# 类型映射表：Markdown 表格中的类型 → 逻辑类型
_TYPE_MAP = {
    "bigint": "integer", "int": "integer", "integer": "integer",
    "smallint": "integer", "bigserial": "integer",
    "varchar": "string", "text": "string", "char": "string",
    "boolean": "boolean", "bool": "boolean",
    "numeric": "decimal", "decimal": "decimal",
    "float": "float", "double": "float", "real": "float",
    "jsonb": "json", "json": "json",
    "timestamp": "datetime", "date": "date", "time": "time",
    "uuid": "uuid", "bytea": "binary",
}


def _normalize_type(raw_type: str) -> str:
    """将 Markdown 表格中的类型描述归一化为逻辑类型。"""
    raw = raw_type.strip().upper()
    # 去掉 WITH TIME ZONE 等后缀
    for suffix in (" WITH TIME ZONE", " WITHOUT TIME ZONE"):
        raw = raw.replace(suffix, "")
    # 去掉括号中的精度
    raw = re.sub(r'\(.*?\)', '', raw).strip()
    return _TYPE_MAP.get(raw.lower(), raw.lower())


def _parse_markdown_table(table_text: str) -> list[dict[str, str]]:
    """解析 Markdown 表格为字典列表。"""
    lines = table_text.strip().split("\n")
    if len(lines) < 3:
        return []
    headers = [c.strip() for c in lines[0].strip("|").split("|")]
    rows = []
    for line in lines[2:]:
        if not line.strip():
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) == len(headers) and any(c for c in cells):
            rows.append(dict(zip(headers, cells)))
    return rows


def _parse_field_constraints(constraint_str: str) -> dict[str, Any]:
    """解析约束字符串，返回字段属性字典。"""
    c = constraint_str.upper().strip()
    result: dict[str, Any] = {}

    if "PRIMARY KEY" in c:
        result["primary_key"] = True
        result["auto_generate"] = True  # PK 通常自动生成
    if "AUTO_INCREMENT" in c or "AUTO" in c:
        result["auto_generate"] = True
    if "NOT NULL" in c:
        result["nullable"] = False
    if "UNIQUE" in c:
        result["unique"] = True

    # DEFAULT 值
    m = re.search(r"DEFAULT\s+['\"]?([^'\",\s]+)['\"]?", c)
    if m:
        result["default"] = m.group(1).lower()

    # ENUM 值
    m = re.search(r"ENUM\(([^)]+)\)", c)
    if m:
        result["values"] = [v.strip().strip("'\"") for v in m.group(1).split(",")]

    return result


def _extract_db_tables_from_sections(db_sections: list[str]) -> dict[str, EntityDef]:
    """从数据库设计章节提取表和字段定义。"""
    entities: dict[str, EntityDef] = {}

    for section in db_sections:
        # 按 ### 子标题拆分各表
        table_blocks = re.split(r'\n(?=###\s)', section)
        current_entity: EntityDef | None = None

        for block in table_blocks:
            # 检测表标题: ### 4.1 赏金任务表 (bounty_tasks)
            header_match = re.search(
                r'###\s+[\d.]+\s+(?:.+?)[\s(]*([a-z_]\w*)\s*\)?\s*$',
                block, re.IGNORECASE | re.MULTILINE
            )
            if header_match:
                table_name = header_match.group(1)
                # 生成实体名: bounty_tasks -> BountyTask
                entity_name = "".join(w.capitalize() for w in table_name.split("_"))
                if entity_name.endswith("s") and not entity_name.endswith("ss"):
                    entity_name = entity_name[:-1]  # bounty_tasks -> BountyTask
                current_entity = EntityDef(name=entity_name, table=table_name)

            # 解析 Markdown 表格
            table_match = re.search(r'(\|.+\|[\r\n]+\|[-| :.]+\|[\r\n]+(?:\|.+\|[\r\n]*)+)', block)
            if table_match and current_entity:
                rows = _parse_markdown_table(table_match.group(1))
                for row in rows:
                    field_name = row.get("字段名", "").strip()
                    raw_type = row.get("类型", "").strip()
                    constraints = row.get("约束", "")
                    description = row.get("说明", "")

                    if not field_name or not raw_type:
                        continue

                    # 从第一列确认是否为当前表（有些表格第一列是表名）
                    first_col_key = list(rows[0].keys())[0] if rows else ""
                    if first_col_key == "表名" and row.get("表名", "") != current_entity.table:
                        continue

                    norm_type = _normalize_type(raw_type)
                    parsed = _parse_field_constraints(constraints)

                    fdef = FieldDef(
                        name=field_name,
                        type=norm_type,
                        primary_key=parsed.get("primary_key", False),
                        auto_generate=parsed.get("auto_generate", False),
                        nullable=parsed.get("nullable", True),
                        unique=parsed.get("unique", False),
                        default=parsed.get("default"),
                        values=parsed.get("values"),
                        description=description,
                    )

                    # 从类型中提取长度: VARCHAR(256) -> max_length=256
                    len_match = re.search(r'\((\d+)\)', raw_type)
                    if len_match and norm_type == "string":
                        fdef.max_length = int(len_match.group(1))

                    # NUMERIC(12,2) -> precision/scale
                    prec_match = re.search(r'\((\d+)\s*,\s*(\d+)\)', raw_type)
                    if prec_match and norm_type == "decimal":
                        fdef.precision = int(prec_match.group(1))
                        fdef.scale = int(prec_match.group(2))

                    current_entity.fields[field_name] = fdef

            if current_entity:
                entities[current_entity.name] = current_entity

    return entities


def _extract_api_endpoints_from_sections(api_sections: list[str]) -> list[ApiEndpointDef]:
    """从 API 接口章节提取端点定义。"""
    endpoints: list[ApiEndpointDef] = []

    for section in api_sections:
        # 解析所有路由表格: | GET | /api/v1/bounties | 说明 | 权限 |
        table_matches = re.findall(r'(\|.+\|[\r\n]+\|[-| :.]+\|[\r\n]+(?:\|.+\|[\r\n]*)+)', section)
        if not table_matches:
            continue

        for table_text in table_matches:
            rows = _parse_markdown_table(table_text)
            for row in rows:
                method = row.get("方法", "").strip().upper()
                path = row.get("路径", "").strip()
                desc = row.get("说明", "")

                if not method or not path:
                    continue

                # 判断是否为标准 HTTP 方法
                if method not in ("GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"):
                    continue

                endpoints.append(ApiEndpointDef(method=method, path=path, description=desc))

        # 提取请求参数（**GET xxx 请求参数** 段落）
        param_match = re.search(
            r'\*\*GET\s+([^\*]+)\s*请求参数\*\*[：:]*\s*\n((?:-\s+.+\n?)+)',
            section
        )
        if param_match:
            param_path = param_match.group(1).strip()
            param_lines = param_match.group(2)
            params: dict[str, str] = {}
            for pline in param_lines.strip().split("\n"):
                pm = re.match(r'-\s+(\w+)\s*[:：]\s*(.+)', pline)
                if pm:
                    params[pm.group(1)] = pm.group(2).strip()
            # 找到对应端点并添加参数
            for ep in endpoints:
                if ep.path == param_path:
                    ep.request_params = params
                    break

        # 提取响应说明
        resp_match = re.search(
            r'\*\*(?:POST|PUT|PATCH|DELETE)\s+([^\*]+)\s*响应说明\*\*[：:]*\s*\n((?:-\s+.+\n?)+)',
            section
        )
        if resp_match:
            resp_path = resp_match.group(1).strip()
            resp_lines = resp_match.group(2)
            resp_notes = "\n".join(
                line.strip().lstrip("- ") for line in resp_lines.strip().split("\n") if line.strip()
            )
            for ep in endpoints:
                if ep.path == resp_path:
                    ep.response_notes = resp_notes
                    break

    return endpoints


def generate_manifest_from_design(design_content: str, project_id: str = "") -> Manifest:
    """从 DESIGN.md 内容中提取结构化信息，生成 Manifest。"""
    manifest = Manifest(version="1.0", project_id=project_id)

    # 1. 提取数据库设计章节（兼容带编号标题如 "## 4. 数据库设计"）
    db_sections = re.findall(
        r'(##\s+[\d.]*\s*[^#\n]*数据库[^\n]*\n.*?)(?=\n##\s+[\d.]*\s*[^#\n]|\Z)',
        design_content, re.DOTALL
    )
    if db_sections:
        manifest.entities = _extract_db_tables_from_sections(db_sections)
        logger.info(f"[契约] 从设计文档中提取了 {len(manifest.entities)} 个实体定义")

    # 2. 提取 API 接口章节（兼容带编号标题如 "## 5. API 接口清单"）
    api_sections = re.findall(
        r'(##\s+[\d.]*\s*[^#\n]*(?:API|接口清单)[^\n]*\n.*?)(?=\n##\s+[\d.]*\s*[^#\n]|\Z)',
        design_content, re.DOTALL
    )
    if api_sections:
        manifest.api_endpoints = _extract_api_endpoints_from_sections(api_sections)
        logger.info(f"[契约] 从设计文档中提取了 {len(manifest.api_endpoints)} 个 API 端点")

    return manifest


# ── YAML 读写 ──────────────────────────────────────────────

MANIFEST_FILENAME = "manifest.yaml"


def save_manifest(manifest: Manifest, workdir: str) -> str:
    """将 manifest 写入 {workdir}/docs/design/manifest.yaml，返回文件路径。"""
    design_dir = os.path.join(workdir, "docs", "design")
    os.makedirs(design_dir, exist_ok=True)
    path = os.path.join(design_dir, MANIFEST_FILENAME)

    data = manifest.to_dict()
    with open(path, "w", encoding="utf-8") as f:
        yaml.dump(data, f, allow_unicode=True, default_flow_style=False, sort_keys=False)

    logger.info(f"[契约] manifest.yaml 已保存: {path} ({os.path.getsize(path)} 字节)")
    return path


def load_manifest(workdir: str) -> Manifest | None:
    """从 {workdir}/docs/design/manifest.yaml 读取 manifest，失败返回 None。"""
    path = os.path.join(workdir, "docs", "design", MANIFEST_FILENAME)
    if not os.path.exists(path):
        return None

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)

        if not data or not isinstance(data, dict):
            return None

        manifest = Manifest(
            version=data.get("version", "1.0"),
            project_id=data.get("project_id", ""),
        )

        # naming conventions
        nc_data = data.get("naming_conventions", {})
        if nc_data:
            manifest.naming_conventions = NamingConventions(
                field_style=nc_data.get("field_style", "snake_case"),
                class_style=nc_data.get("class_style", "PascalCase"),
                function_style=nc_data.get("function_style", "snake_case"),
                api_path_style=nc_data.get("api_path_style", "kebab-case"),
                table_style=nc_data.get("table_style", "snake_case"),
                field_mapping=nc_data.get("field_mapping"),
                auto_transform=nc_data.get("auto_transform", False),
            )

        # entities
        entities_data = data.get("entities", {})
        if entities_data:
            for ename, edata in entities_data.items():
                fields: dict[str, FieldDef] = {}
                for fname, fdata in edata.get("fields", {}).items():
                    fields[fname] = FieldDef(
                        name=fname,
                        type=fdata.get("type", "string"),
                        primary_key=fdata.get("primary_key", False),
                        auto_generate=fdata.get("auto_generate", False),
                        max_length=fdata.get("max_length"),
                        unique=fdata.get("unique", False),
                        nullable=fdata.get("nullable", True),
                        default=fdata.get("default"),
                        values=fdata.get("values"),
                        description=fdata.get("description", ""),
                    )
                manifest.entities[ename] = EntityDef(
                    name=ename,
                    table=edata.get("table", ""),
                    description=edata.get("description", ""),
                    fields=fields,
                    indexes=edata.get("indexes", []),
                )

        # api endpoints
        api_data = data.get("api", {})
        for ep_data in api_data.get("endpoints", []):
            manifest.api_endpoints.append(ApiEndpointDef(
                method=ep_data.get("method", "GET"),
                path=ep_data.get("path", ""),
                description=ep_data.get("description", ""),
                request_params=ep_data.get("request_params", {}),
                response_notes=ep_data.get("response_notes", ""),
            ))

        logger.info(f"[契约] manifest.yaml 加载成功: {len(manifest.entities)} 实体, {len(manifest.api_endpoints)} 端点")
        return manifest

    except Exception as e:
        logger.warning(f"[契约] manifest.yaml 加载失败: {e}")
        return None
