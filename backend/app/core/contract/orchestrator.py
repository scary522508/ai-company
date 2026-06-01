"""并行协调器 — 文件锁 + 符号注册 + 重复检测

使用 asyncio.Lock 保证并发安全（单线程事件循环内）。
按 company_id 隔离，全局管理。
"""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class FileClaim:
    file_path: str
    claimed_by: str        # task_name
    claimed_at: float      # time.monotonic()
    lock_type: str         # "write"
    submitted: bool = False


@dataclass
class SymbolEntry:
    symbol_name: str
    symbol_type: str       # "class" | "function" | "route"
    defined_in: str        # file_path
    defined_by: str        # task_name
    registered_at: float


class ContractOrchestrator:
    """契约协调器 — 管理并行执行时的文件锁和符号注册。"""

    def __init__(self):
        self._file_claims: dict[str, FileClaim] = {}
        self._claim_lock = asyncio.Lock()
        self._symbol_registry: dict[str, list[SymbolEntry]] = {}
        self._task_files: dict[str, list[str]] = {}  # task_name -> [file_paths]

    async def claim_file(
        self,
        file_path: str,
        task_name: str,
        timeout: float = 30.0,
        wait: bool = True,
    ) -> bool:
        """尝试获取文件写锁。

        Args:
            file_path: 目标文件路径
            task_name: 申请者（任务名）
            timeout: 等待超时（秒）
            wait: 是否等待释放

        Returns:
            True 获取成功，False 超时或被占用
        """
        async with self._claim_lock:
            existing = self._file_claims.get(file_path)

            if existing is None:
                self._file_claims[file_path] = FileClaim(
                    file_path=file_path,
                    claimed_by=task_name,
                    claimed_at=time.monotonic(),
                    lock_type="write",
                )
                self._task_files.setdefault(task_name, []).append(file_path)
                return True

            if existing.claimed_by == task_name:
                return True

            if existing.submitted:
                # 前一个任务已提交，可以重新 claim
                self._file_claims[file_path] = FileClaim(
                    file_path=file_path,
                    claimed_by=task_name,
                    claimed_at=time.monotonic(),
                    lock_type="write",
                )
                self._task_files.setdefault(task_name, []).append(file_path)
                return True

            # 文件被其他任务占用
            if not wait:
                logger.debug(f"[协调器] 文件 {file_path} 被 {existing.claimed_by} 占用，不等待")
                return False

        # 等待释放（在锁外 await，让其他 coroutine 可以 submit）
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            await asyncio.sleep(0.5)
            async with self._claim_lock:
                existing = self._file_claims.get(file_path)
                if existing is None or existing.submitted or existing.claimed_by == task_name:
                    self._file_claims[file_path] = FileClaim(
                        file_path=file_path,
                        claimed_by=task_name,
                        claimed_at=time.monotonic(),
                        lock_type="write",
                    )
                    self._task_files.setdefault(task_name, []).append(file_path)
                    return True
        logger.debug(f"[协调器] 等待文件 {file_path} 锁超时 ({timeout}s)")
        return False

    async def submit_file(self, file_path: str, task_name: str) -> None:
        """释放文件锁，标记为已提交。"""
        async with self._claim_lock:
            claim = self._file_claims.get(file_path)
            if claim and claim.claimed_by == task_name:
                claim.submitted = True

    def register_symbol(
        self,
        name: str,
        symbol_type: str,
        file_path: str,
        task_name: str,
    ) -> None:
        """注册一个已定义的符号（类/函数/路由）。"""
        entry = SymbolEntry(
            symbol_name=name,
            symbol_type=symbol_type,
            defined_in=file_path,
            defined_by=task_name,
            registered_at=time.monotonic(),
        )
        self._symbol_registry.setdefault(name, []).append(entry)

    def register_symbols_from_result(self, task_name: str, result_text: str, written_files: list[str]) -> None:
        """从任务输出中批量注册符号。"""
        # 提取类名和函数名（简单正则，足够用于去重检测）
        for fpath in written_files:
            import os
            full_path = os.path.join("", fpath)  # 相对路径
            try:
                import ast
                with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
                ext = os.path.splitext(fpath)[1].lower()

                if ext == ".py":
                    try:
                        tree = ast.parse(content)
                        for node in ast.walk(tree):
                            if isinstance(node, ast.ClassDef):
                                self.register_symbol(node.name, "class", fpath, task_name)
                            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                                self.register_symbol(node.name, "function", fpath, task_name)
                    except SyntaxError:
                        pass
                elif ext in (".ts", ".tsx", ".js", ".vue"):
                    import re
                    classes = re.findall(r'(?:export\s+)?(?:class|interface|type|enum)\s+(\w+)', content)
                    for cls in classes:
                        self.register_symbol(cls, "class", fpath, task_name)
            except Exception:
                pass

    def is_file_claimed(self, file_path: str) -> bool:
        claim = self._file_claims.get(file_path)
        return claim is not None and not claim.submitted

    def get_symbol(self, name: str) -> list[SymbolEntry]:
        return self._symbol_registry.get(name, [])

    def detect_duplicate_symbols(self) -> list[dict[str, Any]]:
        """检测跨任务的重复符号定义。"""
        duplicates = []
        for name, entries in self._symbol_registry.items():
            if len(entries) > 1:
                # 检查是否跨任务
                task_names = set(e.defined_by for e in entries)
                if len(task_names) > 1:
                    duplicates.append({
                        "symbol": name,
                        "type": entries[0].symbol_type,
                        "locations": [
                            {"file": e.defined_in, "task": e.defined_by}
                            for e in entries
                        ],
                    })
        return duplicates

    def get_task_files(self, task_name: str) -> list[str]:
        return self._task_files.get(task_name, [])

    def get_status(self) -> dict[str, Any]:
        active_claims = {
            path: {"by": c.claimed_by, "submitted": c.submitted}
            for path, c in self._file_claims.items()
            if not c.submitted
        }
        return {
            "active_claims": active_claims,
            "total_symbols": len(self._symbol_registry),
            "duplicates": len(self.detect_duplicate_symbols()),
        }

    def reset(self) -> None:
        """重置所有状态。"""
        self._file_claims.clear()
        self._symbol_registry.clear()
        self._task_files.clear()


# ── 全局实例管理 ──────────────────────────────────────────────

_orchestrators: dict[str, ContractOrchestrator] = {}


def get_orchestrator(company_id: str) -> ContractOrchestrator:
    """获取或创建指定项目的协调器实例。"""
    if company_id not in _orchestrators:
        _orchestrators[company_id] = ContractOrchestrator()
    return _orchestrators[company_id]


def reset_orchestrator(company_id: str) -> ContractOrchestrator:
    """重置并返回指定项目的协调器实例。"""
    orch = get_orchestrator(company_id)
    orch.reset()
    return orch


def cleanup_orchestrator(company_id: str) -> None:
    """清理指定项目的协调器实例。"""
    if company_id in _orchestrators:
        _orchestrators[company_id].reset()
        del _orchestrators[company_id]
