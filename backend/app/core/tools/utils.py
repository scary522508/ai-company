"""工具辅助函数

历史备注：此文件原先包含自建 LLM tool loop（streaming、超时重试、上下文截断、缓存命中），
已在 v3.0 重构中全部移除，执行层改为 Claude Code 子进程调用（claude_runner.py）。

当前保留的仅为可能被外部引用的极少量辅助函数。
"""
import json
import logging

logger = logging.getLogger(__name__)


def _try_repair_json(raw: str, tool_name: str = "") -> dict:
    """尝试修复因 max_tokens 截断导致的不完整 JSON。"""
    if not raw:
        return {}
    attempts = [raw, raw + '"}', raw + '"', raw + '}', raw + '"}]}']
    for i, attempt in enumerate(attempts):
        try:
            result = json.loads(attempt)
            if i > 0:
                logger.info(f"[LLM] 工具 {tool_name} args JSON 修复成功 (方案{i})")
            return result
        except (json.JSONDecodeError, ValueError):
            continue
    return {}
