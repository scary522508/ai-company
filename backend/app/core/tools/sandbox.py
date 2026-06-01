"""
沙箱模块 - 使用 contextvars 实现项目级工作目录隔离

所有文件/bash 工具通过 get_workdir() 获取当前项目的工作目录，
确保 Agent 只能操作自己项目的文件。

同时提供 per-task 的文件内容缓存，避免重复磁盘读取。
"""
import os
import sys
from contextvars import ContextVar

# 当前工作目录的 context variable
_current_workdir: ContextVar[str] = ContextVar("current_workdir", default="")

# Per-task 文件内容缓存: ContextVar[FileContentCache | None]
_file_cache_var: ContextVar = ContextVar("file_cache", default=None)


def get_default_workspace_root() -> str:
    """
    Return the default workspace root directory.
    Can be overridden via WORKSPACE_ROOT environment variable.
    Defaults to ./workspace relative to the project root.
    """
    env_root = os.getenv("WORKSPACE_ROOT")
    if env_root:
        return env_root
    if sys.platform == "win32":
        return os.path.join(os.environ.get("USERPROFILE", "C:/Users"), "ai-company-workspace")
    return os.path.join(os.environ.get("HOME", "/tmp"), "ai-company-workspace")


def ensure_workspace_dir(path: str) -> str:
    """
    确保工作目录存在，返回绝对路径。
    如果传入的是相对路径，会基于 default_workspace_root 解析。
    """
    if not os.path.isabs(path):
        path = os.path.join(get_default_workspace_root(), path)
    path = os.path.normpath(path)
    os.makedirs(path, exist_ok=True)
    return path


def set_workdir(path: str) -> None:
    """设置当前工作目录（在执行任务前调用）"""
    _current_workdir.set(path)


def get_workdir() -> str:
    """获取当前工作目录"""
    return _current_workdir.get("")


def resolve_path(relative_path: str) -> str:
    """将相对路径解析为绝对路径（基于 workdir）"""
    workdir = get_workdir()
    if not workdir:
        return os.path.abspath(relative_path)

    # 确保 workdir 是绝对路径
    if not os.path.isabs(workdir):
        workdir = os.path.join(get_default_workspace_root(), workdir)
        workdir = os.path.normpath(workdir)

    # 防止路径逃逸
    target = os.path.normpath(os.path.join(workdir, relative_path))
    if not target.startswith(os.path.normpath(workdir)):
        raise PermissionError(f"Path '{relative_path}' escapes workdir '{workdir}'")
    return target


class FileContentCache:
    """Per-task 文件内容缓存，基于 mtime 校验实现自动失效。

    并发安全：asyncio 是单线程事件循环，dict 操作在同一个 tick 内是原子的。
    file_write/file_edit 在工具循环中已经串行执行，不会产生并发写冲突。

    使用方式：
        init_file_cache()          # 任务开始时调用（通过 contextvars 隔离）
        cache = get_file_cache()   # 在 file_read / file_write / file_edit 中获取
        cache.get(abs_path)        # 读取缓存（命中返回内容，未命中返回 None）
        cache.put(abs_path, content)   # 写入缓存
        cache.invalidate(abs_path)     # 失效单条（文件删除时）
        cache.clear()                  # 清空全部
    """

    __slots__ = ("_cache", "_search_cache", "_written_files")

    def __init__(self):
        # 文件内容缓存: path(abs) -> (content_str, mtime_float)
        self._cache: dict[str, tuple[str, float]] = {}
        # 搜索结果缓存: (tool_name, params_key) -> (result_str, root_mtime_float)
        self._search_cache: dict[tuple[str, str], tuple[str, float]] = {}
        # 本任务已写入过的文件路径（用于 file_write 允许覆盖自己的文件）
        self._written_files: set[str] = set()

    def get(self, abs_path: str) -> str | None:
        """获取缓存内容。若文件已被外部修改则返回 None（自动失效）。

        异常安全：文件不存在、权限不足、路径无效等情况均返回 None，
        不影响正常的磁盘回退读取逻辑。
        """
        entry = self._cache.get(abs_path)
        if entry is None:
            return None
        content, cached_mtime = entry
        try:
            current_mtime = os.path.getmtime(abs_path)
            if current_mtime == cached_mtime:
                return content
            # 文件被修改，自动失效
            del self._cache[abs_path]
        except (OSError, ValueError):
            # FileNotFoundError / PermissionError / ValueError(路径无效) 等
            # 统一处理：移除缓存条目，让调用方回退到磁盘读取
            self._cache.pop(abs_path, None)
        return None

    def put(self, abs_path: str, content: str) -> None:
        """将文件内容写入缓存，记录当前 mtime。

        异常安全：文件不存在或权限不足时静默跳过，
        不影响写入操作本身的成功。
        """
        try:
            mtime = os.path.getmtime(abs_path)
            self._cache[abs_path] = (content, mtime)
        except (OSError, ValueError):
            pass

    def invalidate(self, abs_path: str) -> None:
        """移除单条缓存（文件删除/重命名时调用）。

        同时清除搜索缓存（文件增删会影响搜索结果）。
        """
        self._cache.pop(abs_path, None)
        self._search_cache.clear()

    def clear(self) -> None:
        """清空全部缓存（文件内容 + 搜索结果）。"""
        self._cache.clear()
        self._search_cache.clear()

    def mark_written(self, abs_path: str) -> None:
        """标记文件已由本任务写入（后续 file_write 不再拦截）."""
        self._written_files.add(abs_path)

    def is_written_by_self(self, abs_path: str) -> bool:
        """检查文件是否由本任务创建/写入过。"""
        return abs_path in self._written_files

    def get_search(self, tool_name: str, params_key: str, root_dir: str) -> str | None:
        """获取搜索结果缓存。基于搜索根目录的 mtime 判断是否过期。

        Args:
            tool_name: "search_files" 或 "grep_content"
            params_key: 搜索参数的规范化字符串（如 pattern+directory+file_pattern）
            root_dir: 搜索的根目录绝对路径
        """
        cache_key = (tool_name, params_key)
        entry = self._search_cache.get(cache_key)
        if entry is None:
            return None
        result, cached_mtime = entry
        try:
            current_mtime = os.path.getmtime(root_dir)
            if current_mtime == cached_mtime:
                return result
            del self._search_cache[cache_key]
        except (OSError, ValueError):
            self._search_cache.pop(cache_key, None)
        return None

    def put_search(self, tool_name: str, params_key: str, root_dir: str, result: str) -> None:
        """存储搜索结果缓存。

        Args:
            tool_name: "search_files" 或 "grep_content"
            params_key: 搜索参数的规范化字符串
            root_dir: 搜索的根目录绝对路径
            result: 搜索结果字符串
        """
        try:
            mtime = os.path.getmtime(root_dir)
            self._search_cache[(tool_name, params_key)] = (result, mtime)
        except (OSError, ValueError):
            pass

    @property
    def size(self) -> int:
        """当前缓存条目数（文件内容 + 搜索结果）。"""
        return len(self._cache) + len(self._search_cache)


def init_file_cache() -> FileContentCache:
    """为当前任务初始化文件内容缓存，通过 contextvars 隔离。

    在 _execute_single_task 开头调用，与 set_workdir 配对使用。
    每个并发任务有独立的缓存实例，互不干扰。
    """
    cache = FileContentCache()
    _file_cache_var.set(cache)
    return cache


def get_file_cache() -> FileContentCache | None:
    """获取当前任务的文件内容缓存。未初始化时返回 None。"""
    return _file_cache_var.get(None)
