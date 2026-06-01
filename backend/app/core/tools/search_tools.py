"""
搜索工具 - Agent 可以搜索文件名和文件内容
"""
import os
import fnmatch
from langchain_core.tools import tool
from app.core.tools.sandbox import resolve_path


@tool
def search_files(pattern: str, directory: str = ".") -> str:
    """在目录中搜索匹配模式的文件名（支持 glob 模式如 *.py, **/*.ts）。
    Args:
        pattern: 文件名匹配模式（glob 格式），例如 "*.py", "**/*.tsx"
        directory: 搜索目录（相对于工作目录），默认为根目录
    """
    abs_path = resolve_path(directory)

    # 检查搜索结果缓存
    from app.core.tools.sandbox import get_file_cache
    cache = get_file_cache()
    if cache:
        params_key = f"{pattern}|{directory}"
        cached = cache.get_search("search_files", params_key, abs_path)
        if cached is not None:
            return cached

    if not os.path.isdir(abs_path):
        return f"Error: Directory not found: {directory}"

    matches = []
    # 将 **/*.py 形式的 pattern 拆分为递归目录前缀 + 文件名匹配
    # fnmatch 只能匹配文件名，不处理 **，所以用 os.walk 实现递归
    if "**/" in pattern:
        parts = pattern.split("**/", 1)
        file_pattern = parts[1] if len(parts) > 1 else "*"
    else:
        file_pattern = pattern

    for root, dirs, files in os.walk(abs_path):
        # 跳过隐藏目录和常见的忽略目录
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "__pycache__", ".git", "venv", ".venv")]
        for filename in files:
            if fnmatch.fnmatch(filename, file_pattern):
                rel = os.path.relpath(os.path.join(root, filename), abs_path)
                matches.append(rel)

    if not matches:
        result = f"未找到匹配 '{pattern}' 的文件"
    elif len(matches) > 200:
        result = f"找到 {len(matches)} 个匹配文件（过多，只显示前 200 个）:\n" + "\n".join(matches[:200])
    else:
        result = f"找到 {len(matches)} 个匹配文件:\n" + "\n".join(matches)

    # 写入搜索缓存
    if cache:
        params_key = f"{pattern}|{directory}"
        cache.put_search("search_files", params_key, abs_path, result)
    return result


@tool
def grep_content(pattern: str, directory: str = ".", file_pattern: str = "") -> str:
    """在文件内容中搜索匹配的文本。
    Args:
        pattern: 要搜索的文本或正则表达式
        directory: 搜索目录（相对于工作目录），默认为根目录
        file_pattern: 限定文件名模式（glob 格式），例如 "*.py"，为空则搜索所有文件
    """
    import re

    abs_path = resolve_path(directory)

    # 检查搜索结果缓存
    from app.core.tools.sandbox import get_file_cache
    cache = get_file_cache()
    if cache:
        params_key = f"{pattern}|{directory}|{file_pattern}"
        cached = cache.get_search("grep_content", params_key, abs_path)
        if cached is not None:
            return cached

    if not os.path.isdir(abs_path):
        return f"Error: Directory not found: {directory}"

    try:
        regex = re.compile(pattern, re.IGNORECASE)
    except re.error as e:
        return f"Error: 无效的正则表达式: {e}"

    results = []
    max_results = 100
    count = 0

    for root, dirs, files in os.walk(abs_path):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "__pycache__", ".git", "venv", ".venv")]
        for filename in files:
            if file_pattern and not fnmatch.fnmatch(filename, file_pattern):
                continue

            filepath = os.path.join(root, filename)
            rel_path = os.path.relpath(filepath, abs_path)

            try:
                with open(filepath, "r", encoding="utf-8", errors="replace") as f:
                    for line_num, line in enumerate(f, 1):
                        if regex.search(line):
                            results.append(f"{rel_path}:{line_num}: {line.strip()}")
                            count += 1
                            if count >= max_results:
                                results.append(f"... (结果过多，已截断)")
                                return "\n".join(results)
            except (PermissionError, OSError):
                continue

    if not results:
        result = f"未找到包含 '{pattern}' 的内容"
    else:
        result = f"找到 {count} 处匹配:\n" + "\n".join(results)

    # 写入搜索缓存
    if cache:
        params_key = f"{pattern}|{directory}|{file_pattern}"
        cache.put_search("grep_content", params_key, abs_path, result)
    return result


def register():
    """注册搜索工具到注册表"""
    from app.core.tools.registry import register_tools
    register_tools("search_tools", [search_files, grep_content])
