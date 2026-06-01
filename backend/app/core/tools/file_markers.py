"""
文件标记解析器 — 从 LLM 响应文本中提取 <<<FILE:path>>> 和 <<<EDIT:path>>> 标记并写入磁盘。

独立模块，避免 executor.py 和 utils.py 之间的循环导入。
"""
import re
import logging

logger = logging.getLogger(__name__)

# 文件标记正则：匹配 <<<FILE:path>>> ... <<<END_FILE>>>
_FILE_MARKER_RE = re.compile(r'<<<FILE:(.+?)>>>\n(.*?)<<<END_FILE>>>', re.DOTALL)
_EDIT_MARKER_RE = re.compile(r'<<<EDIT:(.+?)>>>\n(.*?)<<<TO>>>\n(.*?)<<<END_EDIT>>>', re.DOTALL)


def parse_and_write_files(response_text: str) -> tuple[str, list[str]]:
    """从 LLM 响应文本中提取 <<<FILE:path>>> 和 <<<EDIT:path>>> 标记并执行。

    - <<<FILE:path>>> 用于创建新文件（全量写入）
    - <<<EDIT:path>>> 用于修改已有文件（精确替换，token 效率更高）

    Returns:
        (清理后的响应文本, 已操作的文件路径列表)
    """
    written = []

    def _write_match(m):
        path = m.group(1).strip()
        content = m.group(2)
        if content.endswith("\n"):
            content = content[:-1]
        # 防止覆盖已存在的文件
        import os
        from app.core.tools.sandbox import resolve_path
        abs_path = resolve_path(path)
        if os.path.isfile(abs_path):
            existing_size = os.path.getsize(abs_path)
            logger.warning(f"[文件标记] 跳过已存在文件: {path} ({existing_size} 字符)")
            written.append(f"{path}(跳过-已存在)")
            return f"[已跳过已存在文件: {path} ({existing_size} 字符)，如需修改请使用 file_edit]\n"
        try:
            from app.core.tools.file_tools import file_write
            result = file_write.invoke({"path": path, "content": content})
            logger.info(f"[文件标记] 新建文件: {path} → {result}")
            written.append(path)
        except Exception as e:
            logger.error(f"[文件标记] 新建文件失败: {path} → {e}")
        return f"[已写入文件: {path}]\n"

    def _edit_match(m):
        path = m.group(1).strip()
        old_str = m.group(2)
        new_str = m.group(3)
        try:
            from app.core.tools.file_tools import file_edit
            result = file_edit.invoke({"path": path, "old_string": old_str, "new_string": new_str})
            logger.info(f"[文件标记] 编辑文件: {path} → {result}")
            written.append(path)
        except Exception as e:
            logger.error(f"[文件标记] 编辑文件失败: {path} → {e}")
            written.append(f"{path}(编辑失败)")
        return f"[已编辑文件: {path}]\n"

    # 先处理 EDIT（因为文件可能已存在），再处理 FILE（新建）
    cleaned = _EDIT_MARKER_RE.sub(_edit_match, response_text)
    cleaned = _FILE_MARKER_RE.sub(_write_match, cleaned)
    if written:
        logger.info(f"[文件标记] 共操作 {len(written)} 个文件: {written}")
    return cleaned, written
