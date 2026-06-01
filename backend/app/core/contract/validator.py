"""契约校验器 — AST/正则级别的代码一致性检查

支持多语言：Python (ast), TypeScript/JavaScript (正则), Vue (提取 <script> 后委托 TS)。
"""

import ast
import os
import re
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from enum import Enum
from typing import Any

from app.core.contract.manifest import Manifest, ApiEndpointDef

logger = logging.getLogger(__name__)


# ── 枚举和Issue ──────────────────────────────────────────────


class Severity(Enum):
    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"


class CheckCategory(Enum):
    FIELD_MISMATCH = "field_mismatch"
    FIELD_MISSING = "field_missing"
    API_PATH_MISMATCH = "api_path_mismatch"
    NAMING_VIOLATION = "naming_violation"
    DUPLICATE_SYMBOL = "duplicate_symbol"
    SENSITIVE_LEAK = "sensitive_leak"
    SYNTAX_ERROR = "syntax_error"
    IMPORT_BROKEN = "import_broken"


@dataclass
class ValidationIssue:
    severity: Severity
    category: CheckCategory
    message: str
    file_path: str = ""
    line_number: int | None = None
    suggestion: str = ""

    def to_feedback_text(self) -> str:
        loc = f" ({self.file_path}" + (f":{self.line_number}" if self.line_number else "") + ")" if self.file_path else ""
        text = f"[{self.severity.value.upper()}] {self.category.value}: {self.message}{loc}"
        if self.suggestion:
            text += f"\n  建议: {self.suggestion}"
        return text

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity.value,
            "category": self.category.value,
            "message": self.message,
            "file_path": self.file_path,
            "line_number": self.line_number,
            "suggestion": self.suggestion,
        }


@dataclass
class FileSymbolInfo:
    file_path: str
    language: str
    classes: list[str] = field(default_factory=list)
    functions: list[str] = field(default_factory=list)
    fields: list[str] = field(default_factory=list)
    routes: list[str] = field(default_factory=list)  # "GET:/api/v1/tasks"
    api_calls: list[str] = field(default_factory=list)  # "/api/v1/tasks" (前端调用)
    imports: list[str] = field(default_factory=list)
    all_identifiers: set[str] = field(default_factory=set)
    enum_values: list[str] = field(default_factory=list)  # ["PENDING", "SUCCESS", "FAILED", ...]


# ── 基类 ──────────────────────────────────────────────


class BaseValidator(ABC):
    def __init__(self, manifest: Manifest, workdir: str):
        self.manifest = manifest
        self.workdir = workdir

    @abstractmethod
    def supported_extensions(self) -> set[str]:
        ...

    @abstractmethod
    def extract_symbols(self, file_path: str, content: str) -> FileSymbolInfo:
        ...

    def validate_file(self, file_path: str, content: str) -> list[ValidationIssue]:
        symbols = self.extract_symbols(file_path, content)
        issues: list[ValidationIssue] = []
        issues.extend(self._check_field_consistency(file_path, symbols))
        issues.extend(self._check_api_path_consistency(file_path, symbols))
        issues.extend(self._check_sensitive_fields(file_path, content, symbols))
        return issues

    def _check_field_consistency(self, file_path: str, symbols: FileSymbolInfo) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        manifest_fields = self.manifest.get_all_field_names()
        if not manifest_fields:
            return issues

        file_idents = symbols.all_identifiers
        if not file_idents:
            return issues

        for mf in manifest_fields:
            if mf in file_idents or len(mf) < 4:
                continue
            for ident in file_idents:
                if len(ident) < 4:
                    continue
                ratio = SequenceMatcher(None, mf.lower(), ident.lower()).ratio()
                if 0.7 <= ratio < 1.0:
                    severity = Severity.CRITICAL if ratio >= 0.85 else Severity.WARNING
                    issues.append(ValidationIssue(
                        severity=severity,
                        category=CheckCategory.FIELD_MISMATCH,
                        message=f"契约字段 '{mf}' 与代码 '{ident}' 相似度 {ratio:.0%}，可能命名不一致",
                        file_path=file_path,
                        suggestion=f"确认是否应将 '{ident}' 改为 '{mf}'",
                    ))
        return issues

    def _check_api_path_consistency(self, file_path: str, symbols: FileSymbolInfo) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        manifest_endpoints = self.manifest.get_api_endpoints()
        if not manifest_endpoints:
            return issues

        manifest_paths = {ep.path for ep in manifest_endpoints}

        # 检查前端 API 调用路径
        for call_path in symbols.api_calls:
            # 规范化路径（去除模板字符串变量）
            normalized = re.sub(r'\$\{[^}]+\}', '{id}', call_path).rstrip("/")

            # 1. 精确匹配检查（路径是否存在于契约中）
            found_exact = False
            for mp in manifest_paths:
                mp_norm = re.sub(r'\{[^}]+\}', '{id}', mp).rstrip("/")
                if normalized == mp_norm:
                    found_exact = True
                    break

            if found_exact:
                continue

            # 2. 相似路径检测（只比较路径段，避免跨路径噪音）
            call_segments = set(normalized.strip("/").split("/"))
            for mp in manifest_paths:
                mp_norm = re.sub(r'\{[^}]+\}', '{id}', mp).rstrip("/")
                mp_segments = set(mp_norm.strip("/").split("/"))

                # 只在有足够公共路径段时才比较
                common = call_segments & mp_segments
                if len(common) < max(len(call_segments), len(mp_segments)) * 0.5:
                    continue

                ratio = SequenceMatcher(None, normalized, mp_norm).ratio()
                if ratio >= 0.7:
                    severity = Severity.CRITICAL if ratio >= 0.85 else Severity.WARNING
                    issues.append(ValidationIssue(
                        severity=severity,
                        category=CheckCategory.API_PATH_MISMATCH,
                        message=f"API 调用路径 '{call_path}' 与契约定义 '{mp}' 不一致（相似度 {ratio:.0%}）",
                        file_path=file_path,
                        suggestion=f"将 '{call_path}' 改为 '{mp}'",
                    ))
        return issues

    def _check_sensitive_fields(self, file_path: str, content: str, symbols: FileSymbolInfo) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        sensitive_names = {"password", "secret", "token", "api_key", "private_key"}
        manifest_fields = self.manifest.get_all_field_names()
        sensitive_manifest_fields = {f for f in manifest_fields if any(s in f.lower() for s in sensitive_names)}

        if not sensitive_manifest_fields:
            return issues

        # 简单检查：在 API 响应相关代码中是否返回了敏感字段
        for sf in sensitive_manifest_fields:
            # 检查是否出现在序列化/响应中
            patterns = [
                rf'{sf}[^_\w]',  # 直接引用
            ]
            for pattern in patterns:
                if re.search(pattern, content):
                    # 检查上下文是否是排除逻辑（如 exclude, omit）
                    line_no = None
                    for i, line in enumerate(content.split("\n"), 1):
                        if re.search(pattern, line):
                            line_no = i
                            if any(kw in line.lower() for kw in ("exclude", "omit", "hidden", "private", "remove")):
                                break
                            # 如果在 response_model 或 dict() 中出现
                            if any(kw in line.lower() for kw in ("response", "serial", "json", "dict", "return")):
                                issues.append(ValidationIssue(
                                    severity=Severity.WARNING,
                                    category=CheckCategory.SENSITIVE_LEAK,
                                    message=f"敏感字段 '{sf}' 可能暴露在 API 响应中",
                                    file_path=file_path,
                                    line_number=line_no,
                                    suggestion="确保敏感字段不在响应中返回，或使用 exclude 隐藏",
                                ))
                            break
        return issues


# ── Python 校验器 (AST) ──────────────────────────────────────────────


class PythonValidator(BaseValidator):
    def supported_extensions(self) -> set[str]:
        return {".py"}

    def extract_symbols(self, file_path: str, content: str) -> FileSymbolInfo:
        symbols = FileSymbolInfo(file_path=file_path, language="python")
        try:
            tree = ast.parse(content, filename=file_path)
        except SyntaxError:
            return symbols

        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                symbols.classes.append(node.name)
                # 提取类属性
                for item in node.body:
                    if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                        symbols.fields.append(item.target.id)
                    elif isinstance(item, ast.Assign):
                        for target in item.targets:
                            if isinstance(target, ast.Name):
                                symbols.fields.append(target.id)

            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                symbols.functions.append(node.name)

            elif isinstance(node, ast.Import):
                for alias in node.names:
                    symbols.imports.append(alias.name)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    symbols.imports.append(node.module)

        # 提取路由装饰器: @router.get("/path"), @router.post(...)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for decorator in node.decorator_list:
                    route = self._extract_route_from_decorator(decorator)
                    if route:
                        symbols.routes.append(route)

        symbols.all_identifiers = set(symbols.classes + symbols.functions + symbols.fields)
        return symbols

    @staticmethod
    def _extract_route_from_decorator(decorator: ast.expr) -> str | None:
        """从装饰器中提取 HTTP 方法和路径。"""
        # @router.get("/path")
        if isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute):
            method = decorator.func.attr.lower()
            if method in ("get", "post", "put", "delete", "patch"):
                if decorator.args and isinstance(decorator.args[0], ast.Constant):
                    return f"{method.upper()}:{decorator.args[0].value}"
        return None


# ── TypeScript/JavaScript 校验器 (正则) ──────────────────────────────────────────────


class TypeScriptValidator(BaseValidator):
    def supported_extensions(self) -> set[str]:
        return {".ts", ".tsx", ".js", ".jsx"}

    def extract_symbols(self, file_path: str, content: str) -> FileSymbolInfo:
        symbols = FileSymbolInfo(file_path=file_path, language="typescript")

        # imports
        symbols.imports = re.findall(r"""import\s+.*?from\s+['"]([^'"]+)['"]""", content)

        # classes / interfaces / types / enums
        symbols.classes = re.findall(
            r'(?:export\s+)?(?:class|interface|type|enum)\s+(\w+)', content
        )

        # functions
        symbols.functions = re.findall(
            r'(?:export\s+)?(?:async\s+)?function\s+(\w+)', content
        )

        # interface/type 字段
        interface_blocks = re.findall(r'(?:interface|type)\s+\w+\s*(?:=\s*)?\{([^}]+)\}', content)
        for block in interface_blocks:
            fields = re.findall(r'(?:readonly\s+)?(\w+)(?:\?)?\s*[=:]', block)
            symbols.fields.extend(fields)

        # API 调用路径
        symbols.api_calls = re.findall(
            r'(?:axios|fetch|request|api)\.(?:get|post|put|delete|patch)\s*\(\s*["\'`]([^"\'`]+)["\'`]', content
        )
        # 模板字符串路径: `/api/v1/tasks/${id}`
        symbols.api_calls.extend(
            re.findall(r'["\'`](`/api/[^`]+`)', content)
        )
        # 普通字符串中的 API 路径
        symbols.api_calls.extend(
            re.findall(r'["\'](/api/[^"\']+)["\']', content)
        )
        # 去重
        symbols.api_calls = list(dict.fromkeys(symbols.api_calls))

        symbols.all_identifiers = set(symbols.classes + symbols.functions + symbols.fields)
        return symbols


# ── Vue 校验器 (委托 TS) ──────────────────────────────────────────────


class VueValidator(BaseValidator):
    def supported_extensions(self) -> set[str]:
        return {".vue"}

    def __init__(self, manifest: Manifest, workdir: str):
        super().__init__(manifest, workdir)
        self._ts_validator = TypeScriptValidator(manifest, workdir)

    def extract_symbols(self, file_path: str, content: str) -> FileSymbolInfo:
        # 提取 <script> 块（支持 <script setup>）
        script_match = re.search(r'<script[^>]*>(.*?)</script>', content, re.DOTALL)
        if script_match:
            return self._ts_validator.extract_symbols(file_path, script_match.group(1))
        return FileSymbolInfo(file_path=file_path, language="vue")


# ── Java 校验器 (Spring Boot) ──────────────────────────────────────────


class JavaValidator(BaseValidator):
    """Java/Spring Boot 代码符号提取与契约校验"""

    def supported_extensions(self) -> set[str]:
        return {".java"}

    def extract_symbols(self, file_path: str, content: str) -> FileSymbolInfo:
        symbols = FileSymbolInfo(file_path=file_path, language="java")

        # imports
        symbols.imports = re.findall(r'import\s+([\w.]+);', content)

        # classes / enums / interfaces
        symbols.classes = re.findall(
            r'(?:public\s+)?(?:abstract\s+)?(?:class|enum|interface)\s+(\w+)', content
        )

        # methods
        symbols.functions = re.findall(
            r'(?:public|private|protected)\s+\w+(?:<[^>]+>)?\s+(\w+)\s*\(', content
        )

        # Entity fields: @Column, @JoinColumn, basic declarations in entity classes
        entity_fields = re.findall(
            r'(?:private|protected)\s+\w+(?:<[^>]+>)?\s+(\w+)\s*[;=]', content
        )
        symbols.fields.extend(entity_fields)

        # Enum values
        enum_values = re.findall(r'^\s+([A-Z][A-Z_0-9]+)\s*[,\(;]', content, re.MULTILINE)
        symbols.enum_values = enum_values

        # Spring route paths
        route_patterns = [
            r'@(?:Get|Post|Put|Delete|Patch)Mapping\s*\(\s*(?:value\s*=\s*)?["\']([^"\']+)["\']',
            r'@RequestMapping\s*\(\s*(?:value\s*=\s*)?["\']([^"\']+)["\']',
            r'@RequestMapping\s*\(\s*path\s*=\s*["\']([^"\']+)["\']',
        ]
        for pat in route_patterns:
            symbols.api_calls.extend(re.findall(pat, content))

        symbols.api_calls = list(dict.fromkeys(symbols.api_calls))
        symbols.all_identifiers = set(symbols.classes + symbols.functions + symbols.fields)

        return symbols


# ── 调度器 ──────────────────────────────────────────────


class ContractValidator:
    """按文件扩展名分派到具体语言校验器。"""

    def __init__(self, manifest: Manifest, workdir: str):
        self.manifest = manifest
        self.workdir = workdir
        self._validators: list[BaseValidator] = [
            PythonValidator(manifest, workdir),
            TypeScriptValidator(manifest, workdir),
            VueValidator(manifest, workdir),
            JavaValidator(manifest, workdir),
        ]

    def _get_validator(self, file_path: str) -> BaseValidator | None:
        ext = os.path.splitext(file_path)[1].lower()
        for v in self._validators:
            if ext in v.supported_extensions():
                return v
        return None

    def validate_files(self, file_paths: list[str]) -> list[ValidationIssue]:
        """校验多个文件，返回所有问题。"""
        all_issues: list[ValidationIssue] = []
        for fpath in file_paths:
            full_path = os.path.join(self.workdir, fpath) if not os.path.isabs(fpath) else fpath
            if not os.path.exists(full_path):
                continue
            try:
                with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
                issues = self.validate_file_content(fpath, content)
                all_issues.extend(issues)
            except Exception as e:
                logger.warning(f"[契约校验] 读取文件失败 {fpath}: {e}")
        return all_issues

    def validate_file_content(self, file_path: str, content: str) -> list[ValidationIssue]:
        """校验单个文件内容。"""
        validator = self._get_validator(file_path)
        if not validator:
            return []
        return validator.validate_file(file_path, content)

    def validate_task_output(self, task_name: str, result_text: str) -> list[ValidationIssue]:
        """从任务输出文本中提取写入的文件并校验。"""
        written_files = _extract_written_files(result_text)
        if not written_files:
            return []
        return self.validate_files(written_files)

    def get_critical_issues(self, issues: list[ValidationIssue]) -> list[ValidationIssue]:
        return [i for i in issues if i.severity == Severity.CRITICAL]

    def issues_to_feedback(self, issues: list[ValidationIssue]) -> str:
        if not issues:
            return ""
        lines = ["契约自动校验发现以下问题："]
        for issue in issues:
            lines.append(f"  {issue.to_feedback_text()}")
        return "\n".join(lines)


# ── 工具函数 ──────────────────────────────────────────────


def _extract_written_files(result_text: str) -> list[str]:
    """从任务输出中提取 <<<FILE:xxx>>> 标记的文件路径。"""
    pattern = r'<<<FILE:\s*(.+?)>>>\s*\n'
    matches = re.findall(pattern, result_text)
    return list(dict.fromkeys(matches))  # 去重保序
