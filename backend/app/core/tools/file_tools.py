"""
文件工具 - Agent 可以读取、写入、列出和删除项目目录中的文件
"""
import os
from langchain_core.tools import tool
from app.core.tools.sandbox import resolve_path


@tool
def file_read(path: str, head: int = 0, tail: int = 0, offset: int = 0) -> str:
    """读取文件内容，支持分页读取大文件。路径相对于项目工作目录。
    Args:
        path: 文件路径（相对于工作目录）
        head: 只返回前 N 行（默认 0 = 不限制）
        tail: 只返回最后 N 行（默认 0 = 不限制，与 head 互斥）
        offset: 跳过前 N 行后再开始读取（需配合 head 使用，用于分页）
    """
    abs_path = resolve_path(path)

    # 检查文件内容缓存（per-task 隔离，mtime 自动失效）
    from app.core.tools.sandbox import get_file_cache
    cache = get_file_cache()
    if cache and head == 0 and tail == 0 and offset == 0:
        cached = cache.get(abs_path)
        if cached is not None:
            import logging
            logging.getLogger(__name__).debug(f"[file_read] 缓存命中: {path}")
            return cached

    if not os.path.isfile(abs_path):
        return f"Error: File not found: {path}"
    try:
        with open(abs_path, "r", encoding="utf-8") as f:
            all_lines = f.readlines()
        total_lines = len(all_lines)

        if tail > 0:
            lines = all_lines[-tail:]
            range_hint = f"（最后 {min(tail, total_lines)} 行）"
        elif offset > 0 or head > 0:
            start = offset
            end = start + head if head > 0 else total_lines
            lines = all_lines[start:end]
            range_hint = f"（第 {start+1}-{min(end, total_lines)} 行，共 {total_lines} 行）"
        else:
            lines = all_lines
            range_hint = ""

        content = "".join(lines)
        # 最终长度兜底
        max_chars = 50000
        if len(content) > max_chars:
            content = content[:max_chars]
            range_hint += f"，已截断至 {max_chars} 字符"

        header = f"文件: {path} | 共 {total_lines} 行 {range_hint}\n{'─'*40}\n"
        result = header + content
        # 写入缓存（仅全量读取时缓存）
        if cache and head == 0 and tail == 0 and offset == 0:
            cache.put(abs_path, result)
        return result
    except Exception as e:
        return f"Error reading file: {e}"


@tool
def file_write(path: str, content: str, overwrite: bool = False) -> str:
    """写入文件。路径相对于项目工作目录。会自动创建父目录。
    对于已存在的文件：默认返回警告（防止误覆盖），设置 overwrite=true 可强制覆盖。
    修改部分内容时优先使用 file_edit。
    Args:
        path: 文件路径（相对于工作目录）
        content: 文件内容
        overwrite: 是否覆盖已存在的文件（默认 false）
    """
    abs_path = resolve_path(path)

    # 防止覆盖已存在的文件（其他任务可能已创建）
    # 例外：本任务自己创建的文件允许覆盖，或明确设置 overwrite=true
    from app.core.tools.sandbox import get_file_cache
    fc = get_file_cache()
    is_self_written = fc.is_written_by_self(abs_path) if fc else False

    if os.path.isfile(abs_path) and not overwrite and not is_self_written:
        existing_size = os.path.getsize(abs_path)
        return (
            f"[WARNING] 文件 {path} 已存在（{existing_size} 字节）。"
            f"如果你想完全重写此文件，请重新调用 file_write 并设置 overwrite=true。"
            f"如果只想修改部分内容，请使用 file_edit 工具。"
        )

    import logging
    _logger = logging.getLogger(__name__)
    try:
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(content)
        _logger.info(f"[FILE-WRITE] 成功: {abs_path} ({len(content)} 字符)")
        # 失效缓存 + 标记本任务已写入
        if fc:
            fc.invalidate(abs_path)
            fc.mark_written(abs_path)
        return f"OK: 已写入 {path} ({len(content)} 字符)"
    except Exception as e:
        _logger.error(f"[FILE-WRITE] 失败: {abs_path} → {e}")
        return f"Error writing file: {e}"


@tool
def file_list(directory: str = ".") -> str:
    """列出目录中的文件和子目录。
    Args:
        directory: 目录路径（相对于工作目录），默认为根目录
    """
    abs_path = resolve_path(directory)
    if not os.path.isdir(abs_path):
        return f"Error: Directory not found: {directory}"
    try:
        entries = os.listdir(abs_path)
        if not entries:
            return f"目录 '{directory}' 为空"
        result = []
        for entry in sorted(entries):
            full = os.path.join(abs_path, entry)
            prefix = "[DIR]" if os.path.isdir(full) else "[FILE]"
            size = os.path.getsize(full) if os.path.isfile(full) else 0
            result.append(f"{prefix} {entry} ({size} bytes)")
        return "\n".join(result)
    except Exception as e:
        return f"Error listing directory: {e}"


@tool
def file_delete(path: str) -> str:
    """删除文件。路径相对于项目工作目录。
    Args:
        path: 文件路径（相对于工作目录）
    """
    abs_path = resolve_path(path)
    if not os.path.isfile(abs_path):
        return f"Error: File not found: {path}"
    try:
        os.remove(abs_path)
        # 清除缓存
        from app.core.tools.sandbox import get_file_cache
        fc = get_file_cache()
        if fc:
            fc.invalidate(abs_path)
        return f"OK: 已删除 {path}"
    except Exception as e:
        return f"Error deleting file: {e}"


@tool
def file_edit(path: str, old_string: str, new_string: str, replace_all: bool = False) -> str:
    """编辑已有文件：精确替换 old_string 为 new_string。优先使用此工具修改文件，而不是 file_write 重写整个文件。
    Args:
        path: 文件路径（相对于工作目录）
        old_string: 要被替换的原始文本（必须在文件中存在且唯一，除非 replace_all=True）
        new_string: 替换后的新文本
        replace_all: 是否替换所有匹配（默认 false，只替换第一个）
    """
    import logging
    _logger = logging.getLogger(__name__)
    abs_path = resolve_path(path)
    if not os.path.isfile(abs_path):
        return f"Error: File not found: {path}"
    try:
        with open(abs_path, "r", encoding="utf-8") as f:
            content = f.read()
    except Exception as e:
        return f"Error reading file: {e}"

    if not old_string:
        return "Error: old_string 不能为空"

    count = content.count(old_string)
    if count == 0:
        return f"Error: 未在 {path} 中找到 old_string。请确保 old_string 与文件内容完全匹配（包括缩进和换行）。"

    if count > 1 and not replace_all:
        return f"Error: old_string 在文件中出现 {count} 次，不唯一。请提供更多上下文使匹配唯一，或设置 replace_all=True。"

    if replace_all:
        new_content = content.replace(old_string, new_string)
        _logger.info(f"[FILE-EDIT] {path}: 替换 {count} 处")
    else:
        new_content = content.replace(old_string, new_string, 1)
        _logger.info(f"[FILE-EDIT] {path}: 替换 1 处")

    try:
        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(new_content)
        # 更新缓存（file_edit 改变了文件内容，需要刷新缓存）
        from app.core.tools.sandbox import get_file_cache
        fc = get_file_cache()
        if fc:
            fc.invalidate(abs_path)
            fc.mark_written(abs_path)
        return f"OK: 已编辑 {path}（替换 {count} 处，{len(old_string)} → {len(new_string)} 字符）"
    except Exception as e:
        return f"Error writing file: {e}"


# 声明哪些工具是只读的（可并行执行）
READ_ONLY_TOOLS = {"file_read", "file_list", "search_files"}


def register():
    """注册文件工具到注册表"""
    from app.core.tools.registry import register_tools
    register_tools("file_tools", [file_read, file_write, file_edit, file_list, file_delete])
