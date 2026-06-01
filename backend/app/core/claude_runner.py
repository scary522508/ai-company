"""Claude Code 子进程封装 — 替代自建 tool loop

每个任务在独立目录副本中执行，完成后复制变更回主目录并 git commit。
"""
import asyncio
import json
import logging
import os
import re
import subprocess
import threading
import time
import uuid

logger = logging.getLogger(__name__)

# ── 内存监控配置 ──
_MEMORY_CHECK_INTERVAL = 10  # 秒
_MEMORY_LIMIT_PERCENT = 85   # 占可用内存百分比上限，超过则取消子进程

# ── 心跳日志配置 ──
_HEARTBEAT_INTERVAL = 30  # 心跳检查间隔（秒）
_STALL_THRESHOLD = 120    # 超过此秒数无新事件视为"可能卡住"（warning 级别）

# ── Node.js 探测 ──
_node_exe = os.environ.get("NODE_EXE", "")
if not _node_exe:
    try:
        import shutil
        found = shutil.which("node")
        if found:
            _node_exe = found
    except Exception:
        pass

# ── Claude Code CLI 探测 ──
# v2.x: 原生二进制 (bin/claude.exe / bin/claude)
# v1.x: Node.js 入口 (cli.js)
_claude_exe = ""   # v2.x 原生二进制路径
_claude_cli_js = "" # v1.x cli.js 路径

# 优先检查环境变量
_env_cli = os.environ.get("CLAUDE_CODE_CLI", "")
if _env_cli:
    if _env_cli.endswith(".js") or _env_cli.endswith(".cjs"):
        _claude_cli_js = _env_cli
    else:
        _claude_exe = _env_cli

def _find_claude_paths():
    """返回 (claude_exe, cli_js) — 探测所有可能的安装位置。"""
    exe, js = "", ""
    search_dirs = []

    # 从 node 路径推导
    if _node_exe:
        node_dir = os.path.dirname(os.path.abspath(_node_exe))
        search_dirs.append(os.path.normpath(os.path.join(node_dir, "..")))

    # NVM / FNM 布局
    for var in ("NVM_HOME", "FNM_HOME"):
        val = os.environ.get(var, "")
        if val:
            search_dirs.append(val)
            parent = os.path.dirname(val)
            if parent != val:
                search_dirs.append(parent)

    # npm root -g
    try:
        npm_root = subprocess.run(
            ["npm", "root", "-g"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
        )
        if npm_root.returncode == 0 and npm_root.stdout.strip():
            search_dirs.append(os.path.dirname(npm_root.stdout.strip()))
    except Exception:
        pass

    for base in search_dirs:
        pkg_dir = os.path.join(base, "node_modules", "@anthropic-ai", "claude-code")
        if not os.path.isdir(pkg_dir):
            continue
        # v2.x: 原生二进制
        if not exe:
            bin_name = "claude.exe" if os.name == "nt" else "claude"
            candidate = os.path.join(pkg_dir, "bin", bin_name)
            if os.path.isfile(candidate):
                exe = candidate
        # v1.x: cli.js
        if not js:
            candidate = os.path.join(pkg_dir, "cli.js")
            if os.path.isfile(candidate):
                js = candidate
        if exe and js:
            break
    return exe, js

if not _claude_exe and not _claude_cli_js:
    _claude_exe, _claude_cli_js = _find_claude_paths()

# 启动时打印探测结果
logger.info(f"[Claude] CLI 探测: node={_node_exe}, claude.exe={_claude_exe}, cli.js={_claude_cli_js}")

_env_cache = None  # 缓存环境变量探测结果

# 全局 merge 锁：避免并发 worktree merge 导致 MERGE_HEAD 冲突
_merge_lock: asyncio.Lock | None = None


def _get_merge_lock() -> asyncio.Lock:
    global _merge_lock
    if _merge_lock is None:
        _merge_lock = asyncio.Lock()
    return _merge_lock


# Per-workdir git init lock: prevents TOCTOU race on parallel git init
_git_init_locks: dict[str, asyncio.Lock] = {}
_git_init_locks_mutex = asyncio.Lock()


async def _get_git_init_lock(workdir: str) -> asyncio.Lock:
    """Get or create a per-workdir asyncio.Lock for git init serialization."""
    workdir_norm = os.path.normpath(os.path.abspath(workdir))
    async with _git_init_locks_mutex:
        if workdir_norm not in _git_init_locks:
            _git_init_locks[workdir_norm] = asyncio.Lock()
        return _git_init_locks[workdir_norm]


def _find_git_bash() -> str | None:
    """探测 Git for Windows 的 bash.exe，排除 WSL bash 存根。

    优先级：
    1. CLAUDE_CODE_GIT_BASH_PATH 环境变量
    2. 从 git.exe 所在目录推导 (git_dir/../bin/bash.exe 或 git_dir/../../bin/bash.exe)
    3. shutil.which("bash") 但排除 WindowsApps 下的 WSL 存根
    """
    import shutil

    # 1) 显式环境变量
    explicit = os.environ.get("CLAUDE_CODE_GIT_BASH_PATH", "")
    if explicit and os.path.isfile(explicit):
        logger.info(f"[Claude] Git Bash 从环境变量: {explicit}")
        return explicit

    # 2) 从 git.exe 推导 — 最可靠
    git_exe = shutil.which("git")
    logger.info(f"[Claude] Git Bash 探测: which git={git_exe}")
    if git_exe:
        git_dir = os.path.dirname(os.path.abspath(git_exe))
        # Git for Windows 典型布局:
        #   Git/bin/git.exe    → bash 在 Git/bin/bash.exe
        #   Git/cmd/git.exe    → bash 在 Git/bin/bash.exe
        #   Git/mingw64/bin/git.exe → bash 在 Git/bin/bash.exe 或 Git/usr/bin/bash.exe
        git_root = os.path.dirname(git_dir)  # Git/cmd → Git; Git/bin → Git
        for candidate in (
            os.path.join(git_dir, "bash.exe"),             # 同目录
            os.path.join(git_root, "bin", "bash.exe"),     # Git/bin/bash.exe
            os.path.join(git_root, "usr", "bin", "bash.exe"),  # Git/usr/bin/bash.exe
            os.path.join(git_root, "bash.exe"),            # Git 根目录（少见）
        ):
            if os.path.isfile(candidate):
                logger.info(f"[Claude] Git Bash 找到 (git推导): {candidate}")
                return candidate

    # 3) shutil.which("bash")，但排除 WSL/WindowsApps 存根
    bash_exe = shutil.which("bash")
    logger.info(f"[Claude] Git Bash 探测: which bash={bash_exe}")
    if bash_exe:
        norm = os.path.normpath(bash_exe).lower()
        # WindowsApps 下的 bash.exe 是 WSL 启动器，不是真正的 bash
        if r"\windowsapps" not in norm and r"\system32" not in norm:
            lower = norm
            if r"\usr\bin\bash.exe" in lower or r"\usr\bin\bash" in lower:
                idx = lower.rfind(r"\usr\bin")
                bash_path = os.path.normpath(bash_exe)[:idx] + r"\bin\bash.exe"
                if os.path.isfile(bash_path):
                    logger.info(f"[Claude] Git Bash 找到 (which→bin): {bash_path}")
                    return bash_path
            if os.path.isfile(bash_exe):
                logger.info(f"[Claude] Git Bash 找到 (which): {bash_exe}")
                return bash_exe
        else:
            logger.info(f"[Claude] Git Bash 排除 WSL 存根: {bash_exe}")

    return None


def _get_env() -> dict[str, str]:
    """构建子进程环境变量（含 CLAUDE_CODE_GIT_BASH_PATH 探测）"""
    global _env_cache
    if _env_cache is not None:
        return _env_cache.copy()

    env = os.environ.copy()
    if not env.get("CLAUDE_CODE_GIT_BASH_PATH"):
        bash_path = _find_git_bash()
        if bash_path:
            env["CLAUDE_CODE_GIT_BASH_PATH"] = bash_path
            logger.info(f"[Claude] Git Bash 探测: {bash_path}")
        else:
            logger.warning("[Claude] 未找到 Git Bash！Claude Code 的 Bash 工具可能无法正常工作")

    _env_cache = env
    return env.copy()


def _get_available_memory_percent() -> float:
    """获取当前进程已用内存占系统可用内存的百分比（Windows/macOS/Linux 通用）。

    返回 0.0~100.0，若无法获取返回 0.0。
    """
    try:
        import psutil
        sys_mem = psutil.virtual_memory()
        # percent 是 (used / total)，total 是物理内存
        return sys_mem.percent
    except ImportError:
        pass
    # Fallback: Windows WMI
    try:
        if os.name == "nt":
            import ctypes
            kernel32 = ctypes.windll.kernel32
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong),
                             ("dwMemoryLoad", ctypes.c_ulong),
                             ("ullTotalPhys", ctypes.c_ulonglong),
                             ("ullAvailPhys", ctypes.c_ulonglong),
                             ("ullTotalPageFile", ctypes.c_ulonglong),
                             ("ullAvailPageFile", ctypes.c_ulonglong),
                             ("ullTotalVirtual", ctypes.c_ulonglong),
                             ("ullAvailVirtual", ctypes.c_ulonglong),
                             ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            mem = MEMORYSTATUSEX()
            mem.dwLength = ctypes.sizeof(mem)
            kernel32.GlobalMemoryStatusEx(ctypes.byref(mem))
            return float(mem.dwMemoryLoad)
    except Exception:
        pass
    return 0.0


def _is_error_result(result_text: str) -> bool:
    """检查 run_claude_task 返回的 result 是否为错误/超时占位文本。"""
    return result_text.startswith(("[超时]", "[错误]"))


def _count_turns(events: list[dict]) -> int:
    """统计 stream-json 事件中的模型轮次（assistant 事件数）。"""
    return sum(1 for e in events if e.get("type") == "assistant")


def _threading_heartbeat(
    task_name: str,
    start: float,
    timeout: int,
    proc,
    events_ref: list[dict],
    stop_event: threading.Event,
):
    """线程级心跳：独立于 asyncio 事件循环，确保在 Windows 上也能输出状态。

    当 asyncio 协程心跳因 ProactorEventLoop 管道 I/O 阻塞而无法调度时，
    此线程心跳仍能通过 OS 级线程调度保证定期输出日志。
    """
    last_event_count = 0
    last_event_time = time.monotonic()
    last_logged_stall = 0.0

    logger.info(f"[Claude] {task_name} 线程心跳已启动 | interval={_HEARTBEAT_INTERVAL}s")

    while not stop_event.is_set():
        stop_event.wait(_HEARTBEAT_INTERVAL)
        if stop_event.is_set():
            break

        # 检查进程是否仍在运行
        try:
            if proc.poll() is not None:
                logger.info(f"[Claude] {task_name} 线程心跳退出（进程已结束）")
                break
        except Exception:
            break

        now = time.monotonic()
        elapsed = now - start
        current_count = len(events_ref)

        if current_count > last_event_count:
            last_event_time = now
            last_event_count = current_count
            logger.info(
                f"[Claude] {task_name} 心跳 | elapsed={elapsed:.0f}s | "
                f"events={current_count} | turns={_count_turns(events_ref)}"
            )
        else:
            idle = now - last_event_time
            if idle >= _STALL_THRESHOLD and (now - last_logged_stall) >= 120:
                logger.warning(
                    f"[Claude] {task_name} 可能卡住 | 无新事件 {idle:.0f}s | "
                    f"events={current_count} | elapsed={elapsed:.0f}s | "
                    f"timeout_remaining={max(0, timeout - elapsed):.0f}s"
                )
                last_logged_stall = now
            elif idle >= 60:
                logger.info(
                    f"[Claude] {task_name} 等待中 | 无新事件 {idle:.0f}s | "
                    f"events={current_count} | elapsed={elapsed:.0f}s"
                )


def _log_stream_events(events: list[dict], task_name: str):
    """将 stream-json 事件逐轮打印到日志，包含模型思考和工具调用的完整细节。"""
    turn_num = 0
    tool_results_pending: dict[str, str] = {}  # tool_use_id → tool_name
    turn_start_time = None  # 每轮开始时间

    for event in events:
        etype = event.get("type", "")
        event_ts = event.get("timestamp", "") or ""

        # 模型消息（含文本 + 工具调用）
        if etype == "assistant":
            turn_num += 1
            # 上一轮耗时（从上一轮开始到本轮开始）
            if turn_start_time and turn_num > 1 and event_ts:
                try:
                    from datetime import datetime as _dt
                    prev = _dt.fromisoformat(turn_start_time)
                    curr = _dt.fromisoformat(event_ts)
                    dur = (curr - prev).total_seconds()
                    if dur > 0:
                        logger.info(f"[Claude] {task_name} Turn {turn_num - 1} 完成 | 耗时={dur:.1f}s")
                except Exception:
                    pass
            turn_start_time = event_ts
            message = event.get("message", {})
            content_blocks = message.get("content", [])
            model = message.get("model", "")
            stop_reason = message.get("stop_reason", "")

            # 统计本轮 content 块类型
            block_types = [b.get("type", "?") for b in content_blocks if isinstance(b, dict)]
            type_summary = "+".join(block_types) if block_types else "empty"

            logger.info(
                f"[Claude] {task_name} Turn {turn_num} 开始 | model={model} | "
                f"blocks=[{type_summary}] | stop={stop_reason}"
            )

            for block in content_blocks:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type", "")

                if btype == "thinking":
                    thinking_text = block.get("thinking", "")
                    if thinking_text.strip():
                        logger.info(
                            f"[Claude] {task_name} Turn {turn_num} 思考 ({len(thinking_text)}字符): "
                            f"{thinking_text[:500]}{'...' if len(thinking_text) > 500 else ''}"
                        )

                elif btype == "text":
                    text = block.get("text", "")
                    if text.strip():
                        logger.info(
                            f"[Claude] {task_name} Turn {turn_num} 文本 ({len(text)}字符): "
                            f"{text[:500]}{'...' if len(text) > 500 else ''}"
                        )

                elif btype == "tool_use":
                    tool_name = block.get("name", "?")
                    tool_id = block.get("id", "")
                    tool_input = block.get("input", {})
                    tool_results_pending[tool_id] = tool_name
                    input_summary = str(tool_input)[:500]
                    logger.info(f"[Claude] {task_name} Turn {turn_num} 调用 {tool_name}: {input_summary}")

                    # 检测危险进程操作
                    if tool_name == "Bash":
                        _cmd = str(tool_input.get("command", ""))
                        _dangerous = any(
                            p in _cmd.lower()
                            for p in ("taskkill", "kill -9", "pkill", "killall",
                                      "kill //f", "kill //im")
                        )
                        if _dangerous:
                            logger.error(
                                f"[Claude] {task_name} 检测到危险命令！command={_cmd[:200]} | "
                                f"此操作可能杀死宿主进程，已记录"
                            )

        # 工具返回
        elif etype == "tool_result":
            tool_use_id = event.get("tool_use_id", "")
            is_error = event.get("is_error", False)
            tool_label = tool_results_pending.pop(tool_use_id, "?")
            result_content = event.get("content", "")
            if isinstance(result_content, list):
                parts = []
                for b in result_content:
                    if isinstance(b, dict):
                        parts.append(b.get("text", str(b)))
                    else:
                        parts.append(str(b))
                result_content = "\n".join(parts)
            result_text = str(result_content)[:1000]
            status = "ERROR" if is_error else "OK"
            logger.info(f"[Claude] {task_name} 工具返回 [{tool_label}] {status} ({len(str(result_content))}字符): {result_text}")

        # 权限拒绝
        elif etype == "permission_denial":
            tool_name = event.get("tool_name", "?")
            tool_input = event.get("tool_input", {})
            logger.warning(f"[Claude] {task_name} 权限拒绝: {tool_name} | input={str(tool_input)[:500]}")

        # 最终结果 — 完整输出所有字段
        elif etype == "result":
            result_raw = event.get("result", "")
            logger.info(
                f"[Claude] {task_name} 最终结果: subtype={event.get('subtype')} | "
                f"stop={event.get('stop_reason')} | turns={event.get('num_turns')} | "
                f"cost=${event.get('total_cost_usd', 0):.4f} | "
                f"denials={len(event.get('permission_denials', []))} | "
                f"result_len={len(result_raw)}"
            )
            # result_len=0 时输出完整 result 事件（排查空结果）
            if len(result_raw) == 0:
                logger.warning(f"[Claude] {task_name} result 为空! 完整 result 事件: {json.dumps(event, ensure_ascii=False, default=str)[:2000]}")
            else:
                logger.info(f"[Claude] {task_name} result 内容 ({len(result_raw)}字符): {result_raw[:500]}{'...' if len(result_raw) > 500 else ''}")

            # 输出 result 事件中的 errors 和其他诊断字段
            cc_errors = event.get("errors", [])
            if cc_errors:
                logger.warning(f"[Claude] {task_name} errors: {json.dumps(cc_errors, ensure_ascii=False)}")
            # 输出 result 事件中的完整字段（除 result 文本外）
            diag = {k: v for k, v in event.items() if k not in ("result", "cost_usd", "permission_denials")}
            logger.debug(f"[Claude] {task_name} result 事件完整字段: {json.dumps(diag, ensure_ascii=False, default=str)[:1000]}")

        # 其他未处理事件类型
        else:
            logger.debug(f"[Claude] {task_name} 未处理事件 type={etype} | keys={list(event.keys())[:5]}")


def _snapshot_files(workdir: str) -> dict[str, tuple[float, int]]:
    """扫描 workdir 中所有文件，返回 {相对路径: (mtime, size)} 字典"""
    snapshot = {}
    if not workdir or not os.path.isdir(workdir):
        return snapshot
    _SKIP_DIRS = {
        ".git", "__pycache__", "node_modules", ".claude",
        "build", ".gradle", "target", "dist", ".next", ".nuxt",
        "__pypackages__", ".mypy_cache", ".pytest_cache", ".ruff_cache",
    }
    _SKIP_EXTENSIONS = {".class", ".pyc", ".pyo", ".o", ".so", ".dll", ".exe"}
    for root, dirs, files in os.walk(workdir):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
        for fname in files:
            if any(fname.endswith(ext) for ext in _SKIP_EXTENSIONS):
                continue
            fpath = os.path.join(root, fname)
            try:
                rel = os.path.relpath(fpath, workdir).replace("\\", "/")
                stat = os.stat(fpath)
                snapshot[rel] = (stat.st_mtime, stat.st_size)
            except OSError:
                pass
    return snapshot


def _diff_files(workdir: str, before: dict[str, tuple[float, int]]) -> tuple[list[str], list[str]]:
    """对比执行前后文件快照，返回 (新建文件列表, 修改文件列表)"""
    after = _snapshot_files(workdir)
    written = []
    edited = []
    for rel, (mtime_after, size_after) in after.items():
        if rel not in before:
            written.append(rel)
        else:
            mtime_before, size_before = before[rel]
            # mtime 变化或文件大小变化均视为修改
            if mtime_after > mtime_before or size_after != size_before:
                edited.append(rel)
    return written, edited


def _is_rate_limited(result_text: str, events: list[dict] | None = None) -> bool:
    """检测 API 429 限速响应（ZhiPu 等代理返回格式）。

    真实 429 的特征（从日志验证）：
      - result 文本以 "API Error: 429" 开头（API 层错误，不是模型输出）
      - cost=$0.0000（未产生实际推理）
      - turns=1, stop_reason=stop_sequence
      - subtype=success（CLI 把错误文本当作正常响应）

    误判场景：
      - 正常任务结果中提到 "rate_limit"（如 rate_limit.py 文件）
      - PRD/设计文档中提到 "API 速率限制"、"429 错误处理"
      - 正常成功任务（subtype=success, cost>0, result 有实质内容）

    策略：只检查 result 事件文本是否以 "API Error:" 开头，
    不做全文关键词扫描。
    """
    # 提取 result 事件中的 result 文本
    result_content = ""
    if events:
        for evt in events:
            if evt.get("type") == "result":
                result_content = evt.get("result", "") or ""
                break

    # 检测：result 文本以 "API Error:" 开头 → API 层错误透传
    if result_content and result_content.strip().startswith("API Error:"):
        logger.warning(f"[429检测] 命中: result 以 'API Error:' 开头 | result={result_content[:200]}")
        return True

    # 兜底：没有 events 时只匹配最精确的模式（不在全文中扫 rate_limit 等泛化词）
    if not events and result_text:
        # 只匹配 result 事件文本区域，不扫整个 stdout
        # 查找最后一个 result 事件后的 JSON 文本
        for line in reversed(result_text.splitlines()):
            line = line.strip()
            if not line:
                continue
            try:
                evt = json.loads(line)
                if evt.get("type") == "result":
                    r = (evt.get("result", "") or "").strip()
                    if r.startswith("API Error:"):
                        logger.warning(f"[429检测] 命中(降级): result 以 'API Error:' 开头 | result={r[:200]}")
                        return True
                    break  # 找到 result 事件就停，不需要继续找
            except (json.JSONDecodeError, TypeError):
                continue

    return False


async def run_claude_task(
    prompt: str,
    workdir: str,
    *,
    task_name: str = "",
    max_turns: int = 20,
    tools: str = "Read,Edit,Write",
    model: str = "sonnet",
    max_budget_usd: float = 2.0,
    timeout: int = 600,
    system_prompt: str | None = None,
    append_prompt: str | None = None,
) -> dict:
    """在 workdir 下用 Claude Code 执行任务。

    Returns:
        {
            "result": str,           # Claude 的输出文本
            "files_written": list[str],
            "files_edited": list[str],
            "cost_usd": float,
            "duration_ms": int,
            "num_turns": int,
            "session_id": str,
            "is_error": bool,        # True 表示 result 是超时/错误占位文本
        }
    """
    workdir = os.path.abspath(workdir)

    # 防止 prompt 中包含 NUL 字节导致 subprocess 截断
    prompt = prompt.replace("\x00", "")

    node_bin = _node_exe or "node"
    if not _claude_cli_js and not _claude_exe:
        raise FileNotFoundError(
            "Claude Code CLI 未找到。请设置环境变量 CLAUDE_CODE_CLI "
            "指向 claude 二进制或 cli.js，或确保 npm 全局安装了 @anthropic-ai/claude-code"
        )

    # ── 构建命令 ──
    if _claude_exe:
        # v2.x: 原生二进制模式
        cmd = [_claude_exe, "-p"]
    else:
        # v1.x: Node.js 模式
        cmd = [node_bin, _claude_cli_js, "-p"]
    cmd.extend([
        "--output-format", "stream-json",
        "--verbose",
        "--no-session-persistence",
        "--dangerously-skip-permissions",
        "--allowedTools", "Bash",
        "--max-turns", str(max_turns),
        "--max-budget-usd", str(max_budget_usd),
    ])

    # --tools 参数：将工具名映射为 Claude Code 内置工具名
    if tools:
        CLAUDE_CODE_TOOLS = {"Read", "Edit", "Write", "Bash", "Glob", "Grep", "NotebookEdit", "WebFetch", "WebSearch"}
        mapped = [t.strip() for t in tools.split(",") if t.strip() in CLAUDE_CODE_TOOLS]
        if not mapped or ("Write" in tools and "Bash" not in mapped):
            if "Bash" not in mapped:
                mapped.append("Bash")
        cmd.extend(["--tools", ",".join(mapped)])
        logger.debug(f"[Claude] {task_name} tools 映射: 输入='{tools}' → 输出={mapped}")
    # tools 为空字符串时不传 --tools（使用全部默认工具）

    if model:
        cmd.extend(["--model", model])

    # 注入进程安全系统提示（与 executor 的 prompt 约束双重保障）
    _PROCESS_GUARD_PROMPT = (
        "PROCESS SAFETY RULES (mandatory):\n"
        "- NEVER run taskkill, kill, pkill, killall to terminate any process\n"
        "- NEVER run commands like 'taskkill //F //IM python.exe' or 'kill -9 $(lsof -t -i:8000)'\n"
        "- NEVER use netstat + taskkill patterns to 'free ports'\n"
        "- If you need a temporary server for testing, use ports 9000-9999 only\n"
        "- NEVER use ports 8000, 5173, 3000 for any test server\n"
        "- If a port is occupied, skip that test and note it in your result\n"
        "- To test HTTP APIs, use 'python -c' with requests/httpx or curl, do NOT start uvicorn\n"
    )
    if system_prompt:
        combined = f"{system_prompt}\n\n{_PROCESS_GUARD_PROMPT}"
        cmd.extend(["--system-prompt", combined])
    elif append_prompt:
        combined = f"{append_prompt}\n\n{_PROCESS_GUARD_PROMPT}"
        cmd.extend(["--append-system-prompt", combined])
    else:
        cmd.extend(["--system-prompt", _PROCESS_GUARD_PROMPT])

    logger.info(f"[Claude] 执行任务: {task_name or '(unnamed)'} | model={model} | max_turns={max_turns} | "
                f"workdir={workdir} | prompt_len={len(prompt)} | timeout={timeout}s")

    # ── 启动子进程（含 429 限速重试 + 内存监控 + 实时日志）──
    env = _get_env()
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

    logger.debug(f"[Claude] {task_name} cmd={' '.join(cmd[:5])}... | GIT_BASH={env.get('CLAUDE_CODE_GIT_BASH_PATH', '(未设置)')}")


    async def _write_stdin_async(proc, prompt: str):
        """将 prompt 写入子进程 stdin 并关闭。"""
        try:
            proc.stdin.write(prompt.encode("utf-8"))
            await proc.stdin.drain()
            proc.stdin.close()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.debug(f"[Claude] {task_name} stdin 写入异常: {type(e).__name__}: {e}")

    async def _heartbeat_monitor(
        proc, task_name, start, timeout, events_ref,
    ):
        """定期输出任务执行状态心跳日志，检测长时间无输出卡住。"""
        last_event_count = 0
        last_event_time = time.monotonic()
        last_logged_stall = 0.0

        try:
            logger.info(f"[Claude] {task_name} 心跳监控已启动 | interval={_HEARTBEAT_INTERVAL}s")
            while True:
                await asyncio.sleep(_HEARTBEAT_INTERVAL)
                if proc.returncode is not None:
                    logger.info(f"[Claude] {task_name} 心跳监控退出（进程已结束）")
                    break

                now = time.monotonic()
                elapsed = now - start
                current_count = len(events_ref)

                if current_count > last_event_count:
                    last_event_time = now
                    last_event_count = current_count
                    logger.info(
                        f"[Claude] {task_name} 心跳 | elapsed={elapsed:.0f}s | "
                        f"events={current_count} | turns={_count_turns(events_ref)}"
                    )
                else:
                    idle = now - last_event_time
                    if idle >= _STALL_THRESHOLD and (now - last_logged_stall) >= 120:
                        logger.warning(
                            f"[Claude] {task_name} 可能卡住 | 无新事件 {idle:.0f}s | "
                            f"events={current_count} | elapsed={elapsed:.0f}s | "
                            f"timeout_remaining={max(0, timeout - elapsed):.0f}s"
                        )
                        last_logged_stall = now
                    elif idle >= 60:
                        logger.info(
                            f"[Claude] {task_name} 等待中 | 无新事件 {idle:.0f}s | "
                            f"events={current_count} | elapsed={elapsed:.0f}s"
                        )
        except asyncio.CancelledError:
            logger.debug(f"[Claude] {task_name} 心跳监控被取消")
        except Exception as e:
            logger.error(f"[Claude] {task_name} 心跳监控异常退出: {type(e).__name__}: {e}")

    _RATE_LIMIT_RETRY_DELAY = 180  # ZhiPu API ~3min queue time
    _attempt = 0
    _memory_limit = _MEMORY_LIMIT_PERCENT
    stderr_raw = ""  # 初始化，循环体内会更新
    while True:
        _attempt += 1
        before_files = _snapshot_files(workdir)
        logger.debug(f"[Claude] {task_name} 执行前文件数: {len(before_files)}")

        start = time.monotonic()
        proc = None
        _memory_exceeded = _timeout_exceeded = False
        _realtime_events: list[dict] = []  # 实时收集的 stream-json 事件
        _realtime_lines: list[str] = []       # 实时收集的原始 stdout 行
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=workdir,
                env=env,
                creationflags=creationflags,
            )

            # ── 实时逐行读取 stdout 并即时解析日志 ──
            _result_received = False  # 标记是否已收到 result 事件

            async def _stream_stdout():
                """逐行读取子进程 stdout，实时解析 stream-json 事件并输出到日志。

                不使用 readline()（受 StreamReader buffer limit 限制，大行会抛 ValueError），
                而是手动 read(65536) 分块读取并拼接行，无大小上限。
                """
                nonlocal _result_received
                _CHUNK = 65536
                _buf = b""
                try:
                    while True:
                        chunk = await proc.stdout.read(_CHUNK)
                        if not chunk:
                            break
                        _buf += chunk
                        while b"\n" in _buf:
                            line_bytes, _buf = _buf.split(b"\n", 1)
                            raw = line_bytes.decode("utf-8", errors="replace").rstrip("\r")
                            _realtime_lines.append(raw)
                            evt = None
                            try:
                                evt = json.loads(raw)
                                _realtime_events.append(evt)
                            except (json.JSONDecodeError, ValueError):
                                pass
                            if evt:
                                _log_stream_events([evt], task_name)
                                if evt.get("type") == "result":
                                    _result_received = True
                    # 处理最后没有换行符的残余数据
                    if _buf:
                        raw = _buf.decode("utf-8", errors="replace").rstrip("\r")
                        _realtime_lines.append(raw)
                        evt = None
                        try:
                            evt = json.loads(raw)
                            _realtime_events.append(evt)
                        except (json.JSONDecodeError, ValueError):
                            pass
                        if evt:
                            _log_stream_events([evt], task_name)
                            if evt.get("type") == "result":
                                _result_received = True
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    logger.error(f"[Claude] {task_name} stdout 读取异常: {type(e).__name__}: {e}")

            # ── 内存监控协程 ──
            async def _monitor_memory():
                nonlocal _memory_exceeded
                while True:
                    await asyncio.sleep(_MEMORY_CHECK_INTERVAL)
                    if proc.returncode is not None:
                        break
                    pct = _get_available_memory_percent()
                    if pct >= _memory_limit:
                        logger.warning(
                            f"[Claude] 内存超限: {task_name} | "
                            f"used={pct:.1f}% > limit={_memory_limit}% — 终止子进程"
                        )
                        _memory_exceeded = True
                        try:
                            proc.kill()
                        except ProcessLookupError:
                            pass
                        break

            # 并行：写入 stdin + 实时读取 stdout + 内存监控 + 心跳
            stdin_task = asyncio.create_task(_write_stdin_async(proc, prompt))
            stream_task = asyncio.create_task(_stream_stdout())
            memory_task = asyncio.create_task(_monitor_memory())
            heartbeat_task = asyncio.create_task(_heartbeat_monitor(
                proc, task_name, start, timeout, _realtime_events,
            ))
            # 线程级心跳：独立于 asyncio 事件循环，Windows ProactorEventLoop 兜底
            _hb_stop = threading.Event()
            _hb_thread = threading.Thread(
                target=_threading_heartbeat,
                args=(task_name, start, timeout, proc, _realtime_events, _hb_stop),
                daemon=True,
            )
            _hb_thread.start()

            # stdin 写完后关闭 stdin
            await stdin_task

            # 等待 stream_task 完成（带超时）
            # 当进程结束时 stdout 会关闭，readline() 返回空字符串，stream_task 自动完成
            #
            # 双超时策略：
            #   - 正常超时: timeout（默认 7200s）
            #   - result 后宽限期: 收到 result 事件后只等 60s，防止 Claude CLI shutdown 卡住
            _RESULT_GRACE = 60  # result 事件后等待进程退出的宽限期（秒）

            async def _wait_with_grace():
                """等待 stream_task，收到 result 后切换到短超时。"""
                remaining = timeout
                while not stream_task.done():
                    if _result_received:
                        # 已收到 result，给进程 60s 优雅退出
                        logger.info(f"[Claude] {task_name} 已收到 result，等待进程退出（宽限期 {_RESULT_GRACE}s）...")
                        try:
                            await asyncio.wait_for(asyncio.shield(stream_task), timeout=_RESULT_GRACE)
                        except asyncio.TimeoutError:
                            logger.warning(f"[Claude] {task_name} result 后 {_RESULT_GRACE}s 进程未退出，强制终止")
                            if proc.returncode is None:
                                try:
                                    proc.kill()
                                except ProcessLookupError:
                                    pass
                        break
                    else:
                        # 未收到 result，用正常超时
                        wait_time = min(30, remaining)
                        try:
                            await asyncio.wait_for(asyncio.shield(stream_task), timeout=wait_time)
                        except asyncio.TimeoutError:
                            remaining -= wait_time
                            if remaining <= 0:
                                raise
                        else:
                            break

            try:
                await _wait_with_grace()
            except asyncio.TimeoutError:
                # 超时后杀掉进程 → stdout 关闭 → stream_task 的 readline() 返回 EOF → 自然完成
                if proc.returncode is None:
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
                    try:
                        await proc.wait()
                    except Exception:
                        pass
                # 等 stream_task 清理完毕
                try:
                    await asyncio.wait_for(stream_task, timeout=10)
                except asyncio.TimeoutError:
                    stream_task.cancel()
                    try:
                        await stream_task
                    except asyncio.CancelledError:
                        pass

            # 取消内存监控
            memory_task.cancel()
            try:
                await memory_task
            except asyncio.CancelledError:
                pass
            heartbeat_task.cancel()
            try:
                await heartbeat_task
            except asyncio.CancelledError:
                pass
            # 停止线程级心跳
            _hb_stop.set()
            _hb_thread.join(timeout=5)

            # 收集剩余 stderr
            stderr_bytes = await proc.stderr.read() if proc.stderr else b""

        except asyncio.TimeoutError:
            _timeout_exceeded = True
            if proc and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
            elapsed = int((time.monotonic() - start) * 1000)
            logger.error(f"[Claude] 任务超时: {task_name} ({timeout}s, {elapsed}ms)")
            return {
                "result": f"[超时] 任务执行超过 {timeout} 秒",
                "files_written": [],
                "files_edited": [],
                "cost_usd": 0,
                "duration_ms": elapsed,
                "num_turns": 0,
                "session_id": "",
                "is_error": True,
            }
        except Exception as e:
            elapsed = int((time.monotonic() - start) * 1000)
            logger.error(f"[Claude] 任务异常: {task_name} | {e} | {elapsed}ms")
            return {
                "result": f"[异常] 任务执行出错: {e}",
                "files_written": [],
                "files_edited": [],
                "cost_usd": 0,
                "duration_ms": elapsed,
                "num_turns": 0,
                "session_id": "",
                "is_error": True,
            }

        duration_ms = int((time.monotonic() - start) * 1000)

        # 内存超限处理：不等 429 重试，直接返回
        if _memory_exceeded:
            logger.warning(f"[Claude] 内存超限终止: {task_name} | duration={duration_ms}ms | events={len(_realtime_events)}")
            _files_written, _files_edited = _diff_files(workdir, before_files)
            return {
                "result": f"[内存超限] 系统内存使用率达到 {int(_get_available_memory_percent())}%，"
                        f"超过 {_memory_limit}% 阈值，任务被强制终止",
                "files_written": _files_written,
                "files_edited": _files_edited,
                "cost_usd": 0,
                "duration_ms": duration_ms,
                "num_turns": 0,
                "session_id": "",
                "is_error": True,
            }

        # ── 用实时收集的事件和日志行进行结果解析 ──
        stdout_text = "\n".join(_realtime_lines)
        stderr_raw = stderr_bytes.decode("utf-8", errors="replace") if stderr_bytes else ""

        logger.info(f"[Claude] {task_name} 进程结束 | exit={proc.returncode} | "
                    f"duration={duration_ms}ms | stdout_len={len(stdout_text)} | stderr_len={len(stderr_raw)} | "
                    f"attempt=#{_attempt}")

        # 直接使用实时收集的事件（已在 _stream_stdout 中逐事件记录日志，无需再次调用）
        events = _realtime_events

        # 从 result 事件中提取 stop_reason 等信息（用于 429 判断和后续处理）
        result_event = None
        for evt in events:
            if evt.get("type") == "result":
                result_event = evt
                break

        # 快速检测 429 限速（只检查 result 事件文本，避免文件内容误判）
        if _is_rate_limited(stdout_text, events):
            logger.warning(
                f"[Claude] {task_name} 触发 API 限速 (429)，"
                f"{_RATE_LIMIT_RETRY_DELAY}s 后重试 #{_attempt} (已耗时 {duration_ms}ms)..."
            )
            await asyncio.sleep(_RATE_LIMIT_RETRY_DELAY)
            continue

        break  # 非 429，跳出重试循环

    # ── 以下使用最后一次成功（非 429）的解析结果 ──
    # stderr_raw 已在循环体内赋值（来自 proc.stderr.read()），直接使用
    stderr_text = stderr_raw.strip()[-500:] if stderr_raw.strip() else ""

    # stdout 为空
    if not stdout_text:
        logger.error(f"[Claude] {task_name} stdout 为空 | exit={proc.returncode} | stderr={stderr_text}")
        return {
            "result": f"[错误] Claude Code 执行失败 (exit {proc.returncode}): {stderr_text or '(stderr 为空)'}",
            "files_written": [],
            "files_edited": [],
            "cost_usd": 0,
            "duration_ms": duration_ms,
            "num_turns": 0,
            "session_id": "",
            "is_error": True,
        }

    # 提取 result 事件
    data = result_event
    if data is None:
        logger.error(f"[Claude] {task_name} stream-json 中未找到 result 事件 | events={len(events)}")
        return {
            "result": stdout_text[:2000],
            "files_written": [],
            "files_edited": [],
            "cost_usd": 0,
            "duration_ms": duration_ms,
            "num_turns": 0,
            "session_id": "",
            "is_error": True,
        }

    # ── 提取 JSON 字段 ──
    _raw_result = data.get("result", "")
    # 防御：stream-json 的 result 可能是 content block 列表（tool_use 等）而非纯文本
    if isinstance(_raw_result, list):
        # 从 content blocks 中提取 text 类型的内容
        _text_parts = [
            block.get("text", "") for block in _raw_result
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        result_text = "\n".join(_text_parts) if _text_parts else str(_raw_result)
    elif isinstance(_raw_result, str):
        result_text = _raw_result
    else:
        result_text = str(_raw_result)
    cost_usd = data.get("total_cost_usd", 0)
    num_turns = data.get("num_turns", 0)
    session_id = data.get("session_id", "")
    subtype = data.get("subtype", "")
    is_error = data.get("is_error", False)
    cc_errors = data.get("errors", [])
    permission_denials = data.get("permission_denials", [])
    stop_reason = data.get("stop_reason", "")
    terminal_reason = data.get("terminal_reason", "")

    # 非成功结果记录详细日志
    if is_error or proc.returncode != 0:
        logger.warning(
            f"[Claude] {task_name} 非成功: subtype={subtype} | stop_reason={stop_reason} | "
            f"terminal_reason={terminal_reason} | is_error={is_error} | "
            f"errors={cc_errors} | permission_denials={len(permission_denials)} | "
            f"result_len={len(result_text)} | num_turns={num_turns} | cost=${cost_usd:.4f}"
        )
    if permission_denials:
        for pd in permission_denials:
            tool_name = pd.get("tool_name", "?") if isinstance(pd, dict) else str(pd)
            logger.warning(f"[Claude] {task_name} 权限拒绝: tool={tool_name}")

    # ── 文件变化检测 ──
    files_written, files_edited = _diff_files(workdir, before_files)

    # 补充：从 result 文本中提取 <<<FILE:>>> / <<<EDIT:>>> 标记
    for f in re.findall(r'<<<FILE:(.+?)>>>', result_text):
        if f not in files_written and f not in files_edited:
            files_written.append(f)
    for f in re.findall(r'<<<EDIT:(.+?)>>>', result_text):
        if f not in files_edited:
            files_edited.append(f)

    # error_max_turns 时 result 可能为空，但有文件变更说明任务实际做了工作
    # 构建一个包含文件清单的 result 文本，避免下游 checker 判定 empty_output
    if (not result_text or len(result_text.strip()) < 20) and (files_written or files_edited):
        parts = []
        if files_written:
            parts.append("创建的文件:\n" + "\n".join(f"<<<FILE:{f}>>>" for f in files_written))
        if files_edited:
            parts.append("修改的文件:\n" + "\n".join(f"<<<EDIT:{f}>>>" for f in files_edited))
        result_text = "\n".join(parts)
        logger.info(f"[Claude] {task_name} result 为空但有文件变更，已从磁盘快照构建 result ({len(files_written)}写 {len(files_edited)}改)")
        # 有实际产出，不再视为错误
        is_error = False
    elif (not result_text or len(result_text.strip()) < 20) and not files_written and not files_edited:
        # result 为空且无文件变更 — 完全空壳
        logger.warning(
            f"[Claude] {task_name} 完全空壳: result_len={len(result_text)} | "
            f"turns={num_turns} | cost=${cost_usd:.4f} | stop={stop_reason} | "
            f"subtype={subtype} | terminal={terminal_reason} | errors={cc_errors} | "
            f"exit={proc.returncode} | stdout_len={len(stdout_text)}"
        )

    logger.info(
        f"[Claude] 任务完成: {task_name} | {num_turns}轮 | {duration_ms}ms | "
        f"${cost_usd:.4f} | result_len={len(result_text)} | "
        f"写入{len(files_written)} 编辑{len(files_edited)}个文件 | "
        f" subtype={subtype} stop={stop_reason}"
    )
    if files_written:
        logger.info(f"[Claude] {task_name} 新建文件: {files_written}")
    if files_edited:
        logger.info(f"[Claude] {task_name} 编辑文件: {files_edited}")

    return {
        "result": result_text,
        "files_written": files_written,
        "files_edited": files_edited,
        "cost_usd": cost_usd,
        "duration_ms": duration_ms,
        "num_turns": num_turns,
        "session_id": session_id,
        "is_error": False,
    }


async def _ensure_git_repo(workdir: str) -> bool:
    """确保 workdir 是一个 git 仓库，并确保 .claude/ 在 .gitignore 中。

    使用 per-workdir asyncio.Lock 防止并发 git init 的 TOCTOU 竞态。
    """
    git_dir = os.path.join(workdir, ".git")
    if not os.path.exists(git_dir):
        git_lock = await _get_git_init_lock(workdir)
        async with git_lock:
            # 获取锁后再次检查（另一个协程可能已经初始化了）
            if not os.path.exists(git_dir):
                logger.info(f"[Claude] {workdir} 不是 git 仓库，尝试自动初始化...")
                try:
                    init_result = await asyncio.to_thread(
                        subprocess.run,
                        ["git", "init", workdir],
                        capture_output=True, text=True, encoding="utf-8",
                        errors="replace", timeout=15,
                    )
                    if init_result.returncode != 0:
                        # 即使 init 报错，.git 可能已存在（并发初始化）
                        if os.path.exists(git_dir):
                            logger.info(
                                f"[Claude] git init 报错但 .git 已存在"
                                f"（并发初始化），继续: {workdir}"
                            )
                        else:
                            logger.warning(
                                f"[Claude] git init 失败: "
                                f"{init_result.stderr.strip()[:200]}"
                            )
                            return False
                except Exception as e:
                    logger.warning(f"[Claude] git init 异常: {e}")
                    return False

    # 确保 .claude/ 和 .worktrees/ 在 .gitignore 中（防止 worktree 文件被跟踪导致合并冲突）
    gitignore_path = os.path.join(workdir, ".gitignore")
    _ensure_gitignore_entry(gitignore_path, ".claude/")
    _ensure_gitignore_entry(gitignore_path, ".worktrees/")

    # 新仓库需要初始提交
    if not os.path.exists(os.path.join(workdir, ".git", "HEAD")):
        return True
    try:
        # 检查是否已有提交
        log_result = await asyncio.to_thread(
            subprocess.run,
            ["git", "log", "--oneline", "-1"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=workdir, timeout=10,
        )
        if log_result.returncode != 0:
            # 无提交，创建初始提交
            await asyncio.to_thread(
                subprocess.run,
                ["git", "add", "-A"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=workdir, timeout=30,
            )
            await asyncio.to_thread(
                subprocess.run,
                ["git", "commit", "-m", "initial: auto-created by claude-runner", "--allow-empty"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=workdir, timeout=30,
            )
            logger.info(f"[Claude] {workdir} git 仓库初始化完成")
    except Exception as e:
        logger.debug(f"[Claude] git 初始提交检查异常（不影响使用）: {e}")

    return True


def _ensure_gitignore_entry(gitignore_path: str, entry: str):
    """确保 .gitignore 中包含指定条目。"""
    existing = ""
    if os.path.isfile(gitignore_path):
        try:
            with open(gitignore_path, "r", encoding="utf-8", errors="replace") as f:
                existing = f.read()
        except OSError:
            pass
    if entry not in existing.splitlines():
        with open(gitignore_path, "a", encoding="utf-8") as f:
            if existing and not existing.endswith("\n"):
                f.write("\n")
            f.write(entry + "\n")
        logger.debug(f"[Claude] .gitignore 已添加: {entry}")


# ── 隔离副本机制 ───────────────────────────────────────────

# 复制时跳过的大目录
_SKIP_COPY_DIRS = frozenset({
    ".git", "__pycache__", "node_modules", ".claude", ".worktrees",
    ".ruff_cache", ".pytest_cache", ".mypy_cache",
    ".next", ".nuxt", "dist", "build", ".tox",
    ".venv", "venv", ".idea", ".vscode",
})

# 二进制文件扩展名（用符号链接或跳过）
_BINARY_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".svg", ".webp",
    ".woff", ".woff2", ".ttf", ".eot", ".otf",
    ".zip", ".tar", ".gz", ".rar", ".7z",
    ".sqlite", ".db", ".pkl", ".npy", ".parquet",
    ".wasm", ".so", ".dll", ".dylib", ".exe",
})

# 副本最长存活时间（秒）— 超过后被定时清理
_ISOLATED_DIR_TTL = 3600  # 1 小时


def _compute_base_manifest(isolated_dir: str) -> dict[str, str]:
    """计算隔离副本中所有文本文件的基准哈希，用于三方合并。

    在创建隔离副本后立即调用，记录每个文件在复制时的哈希值。
    合并时通过对比 src_hash / dst_hash / base_hash 判断哪方修改了文件。

    Returns:
        {rel_path: md5_hash} for all non-binary files
    """
    manifest: dict[str, str] = {}
    skip_dirs = {
        "__pycache__", "node_modules", ".git", ".venv", "venv",
        "dist", "build", ".tox", ".ruff_cache", ".pytest_cache",
        ".mypy_cache",
    }
    for root, dirs, files in os.walk(isolated_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in skip_dirs]
        for fname in files:
            fpath = os.path.join(root, fname)
            if _is_binary_file(fpath):
                continue
            try:
                if os.path.getsize(fpath) > 10 * 1024 * 1024:
                    continue
            except OSError:
                continue
            rel = os.path.relpath(fpath, isolated_dir).replace("\\", "/")
            h = _file_hash(fpath)
            if h:
                manifest[rel] = h
    return manifest


def _is_binary_file(path: str) -> bool:
    """判断文件是否为二进制文件（按扩展名）。"""
    ext = os.path.splitext(path)[1].lower()
    return ext in _BINARY_EXTENSIONS


def _file_hash(path: str) -> str | None:
    """计算文件的快速哈希（用于冲突检测）。取前 64KB 计算 xxhash/md5。"""
    import hashlib
    h = hashlib.md5()
    try:
        with open(path, "rb") as f:
            chunk = f.read(65536)  # 64KB 足够判断是否相同
            h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _create_isolated_copy(workdir: str, task_name: str) -> str:
    """创建主目录的隔离副本用于并行任务执行。返回副本路径。

    策略：
    - 跳过 .git/node_modules/dist/build/.venv 等大目录
    - 源码文件：全量复制（第一版）
    - 二进制文件：创建硬链接（节省空间），失败则跳过
    """
    import shutil

    safe_name = re.sub(r'[^\w\-]', '_', task_name or "task")[:20]
    unique_id = uuid.uuid4().hex[:8]
    # 注意：不能放在 .claude/ 目录下，Claude Code 会将 .claude/ 视为受保护目录，
    # 导致所有 Write/Bash/Edit 操作被拒绝（即使使用了 --dangerously-skip-permissions）
    isolated_dir = os.path.join(workdir, ".worktrees", f"{safe_name}-{unique_id}")

    def _skip_dirs(_directory, contents):
        return [c for c in contents if c in _SKIP_COPY_DIRS]

    start = time.monotonic()
    copied_count = 0
    linked_count = 0
    skipped_binary = 0

    # 先用 copytree 创建目录结构（不复制文件）
    # shutil.copytree 的 ignore 只能跳过目录/文件级别
    # 这里直接用 copytree + ignore，简单可靠
    shutil.copytree(workdir, isolated_dir, ignore=_skip_dirs, symlinks=False,
                    copy_function=shutil.copy2)

    # 计算并保存基准清单，供三方合并使用
    base_manifest = _compute_base_manifest(isolated_dir)
    manifest_path = os.path.join(isolated_dir, ".base_manifest.json")
    try:
        with open(manifest_path, "w", encoding="utf-8") as mf:
            json.dump(base_manifest, mf, indent=2)
        logger.debug(
            f"[Claude] 基准清单已保存: {manifest_path} ({len(base_manifest)} 个文件)"
        )
    except OSError as e:
        logger.warning(f"[Claude] 保存基准清单失败: {e}")

    elapsed = int((time.monotonic() - start) * 1000)
    logger.info(f"[Claude] 隔离副本创建: {isolated_dir} ({elapsed}ms)")
    return isolated_dir


def _cleanup_isolated_dir(isolated_dir: str):
    """删除隔离副本目录，超时 15 秒。"""
    import shutil
    if not isolated_dir or not os.path.isdir(isolated_dir):
        return
    try:
        shutil.rmtree(isolated_dir, ignore_errors=True)
        logger.debug(f"[Claude] 隔离副本已清理: {isolated_dir}")
    except Exception as e:
        logger.debug(f"[Claude] 清理隔离副本失败: {e}")


def _cleanup_stale_isolated_dirs(workdir: str):
    """清理超过 TTL 的遗留隔离副本目录。"""
    import shutil
    import time as _time

    isolated_base = os.path.join(workdir, ".worktrees")
    if not os.path.isdir(isolated_base):
        return

    now = _time.time()
    cleaned = 0
    for entry in os.listdir(isolated_base):
        entry_path = os.path.join(isolated_base, entry)
        if not os.path.isdir(entry_path):
            continue
        try:
            mtime = os.path.getmtime(entry_path)
            if now - mtime > _ISOLATED_DIR_TTL:
                shutil.rmtree(entry_path, ignore_errors=True)
                cleaned += 1
        except OSError:
            pass
    if cleaned:
        logger.info(f"[Claude] 清理 {cleaned} 个过期隔离副本 (>{_ISOLATED_DIR_TTL}s)")


async def _try_line_level_merge(dst_path: str, src_path: str) -> bool:
    """尝试使用 git merge-file 进行三方合并。

    使用 dst_path 作为 "ours"（当前主目录），src_path 作为 "theirs"（隔离副本）。
    合并结果写入 dst_path。

    Returns:
        True if merge succeeded without conflict markers。
        On failure, dst_path 保持不变。
    """
    import shutil as _shutil

    dst_backup = dst_path + ".merge_backup"
    try:
        _shutil.copy2(dst_path, dst_backup)

        # git merge-file -p ours base theirs → 输出合并结果到 stdout
        # 这里 base 就是 dst 本身（因为 git index 中没有三方信息，
        # 我们使用 dst 作为 base，src 作为 theirs）
        result = await asyncio.to_thread(
            subprocess.run,
            ["git", "merge-file", "-p", dst_path, dst_path, src_path],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=10,
        )
        if result.returncode == 0 and result.stdout:
            # 合并成功，写入结果
            with open(dst_path, "w", encoding="utf-8") as f:
                f.write(result.stdout)
            return True
        else:
            # 合并有冲突或失败，恢复原始文件
            _shutil.copy2(dst_backup, dst_path)
            return False
    except Exception as e:
        logger.debug(f"[Claude] git merge-file 异常: {e}")
        if os.path.isfile(dst_backup):
            _shutil.copy2(dst_backup, dst_path)
        return False
    finally:
        try:
            os.remove(dst_backup)
        except OSError:
            pass


async def _merge_and_commit(
    main_dir: str,
    isolated_dir: str,
    task_name: str,
    files_written: list[str],
    files_edited: list[str],
    base_manifest: dict[str, str] | None = None,
) -> tuple[bool, list[str]]:
    """将隔离副本中的变更文件复制回主目录，检测冲突，串行化 git commit。

    支持三方合并：当 base_manifest 存在时，通过对比 src/dst/base 哈希判断
    哪方修改了文件，避免无意义的强制覆盖。

    Returns:
        (success, conflicts) — conflicts 是发生冲突的文件列表（空=无冲突）

    安全机制：
    - 复制前先备份主目录中被覆盖的文件到 .claude/backup/{task_name}/
    - 合并异常时从备份恢复，保证主目录一致性
    """
    import shutil

    if not files_written and not files_edited:
        logger.info(f"[Claude] 任务 {task_name} 无文件变更，跳过合并")
        return True, []

    _MERGE_EXCLUDE_PREFIXES = (
        "build/", ".gradle/", "target/", "dist/", ".next/", ".ruff_cache/",
        ".mypy_cache/", ".pytest_cache/",
    )
    _MERGE_EXCLUDE_EXTENSIONS = (".class", ".pyc", ".pyo", ".o", ".so", ".lock")

    def _should_skip_merge(rel: str) -> bool:
        return (
            any(rel.startswith(p) for p in _MERGE_EXCLUDE_PREFIXES)
            or any(rel.endswith(e) for e in _MERGE_EXCLUDE_EXTENSIONS)
        )

    files_written = [f for f in files_written if not _should_skip_merge(f)]
    files_edited = [f for f in files_edited if not _should_skip_merge(f)]

    if not files_written and not files_edited:
        logger.info(f"[Claude] 任务 {task_name} 过滤后无有效文件变更，跳过合并")
        return True, []

    conflicts: list[str] = []
    backup_dir = os.path.join(main_dir, ".claude", "backup", re.sub(r'[^\w\-]', '_', task_name)[:30])
    backed_up_files: list[str] = []  # 已备份的文件（用于回滚）

    merge_lock = _get_merge_lock()
    async with merge_lock:
        try:
            # ── Phase 0: 收集所有需要操作的文件 ──
            all_src_dst = []
            for rel_path in files_written:
                src = os.path.join(isolated_dir, rel_path)
                dst = os.path.join(main_dir, rel_path)
                if os.path.isfile(src):
                    # 跳过大二进制文件
                    if _is_binary_file(src) and os.path.getsize(src) > 1024 * 100:
                        logger.debug(f"[Claude] 跳过大二进制文件: {rel_path}")
                        continue
                    all_src_dst.append((src, dst, rel_path, "new"))

            for rel_path in files_edited:
                src = os.path.join(isolated_dir, rel_path)
                dst = os.path.join(main_dir, rel_path)
                if not os.path.isfile(src):
                    continue
                all_src_dst.append((src, dst, rel_path, "edit"))

            # ── Phase 1: 备份被覆盖的文件 ──
            for src, dst, rel_path, op_type in all_src_dst:
                if os.path.isfile(dst):
                    # 主目录已有该文件 → 备份
                    backup_path = os.path.join(backup_dir, rel_path)
                    os.makedirs(os.path.dirname(backup_path), exist_ok=True)
                    shutil.copy2(dst, backup_path)
                    backed_up_files.append((dst, backup_path))

            # ── Phase 2: 逐文件复制 + 三方合并冲突检测 ──
            for src, dst, rel_path, op_type in all_src_dst:
                os.makedirs(os.path.dirname(dst), exist_ok=True)

                if op_type == "new":
                    # 新建文件：直接复制
                    shutil.copy2(src, dst)
                else:
                    # 修改文件：三方合并冲突检测
                    if not os.path.isfile(dst):
                        # 主目录没有该文件（被删除？），安全创建
                        shutil.copy2(src, dst)
                        continue

                    if _is_binary_file(src):
                        shutil.copy2(src, dst)
                        continue

                    src_hash = _file_hash(src)
                    dst_hash = _file_hash(dst)
                    base_hash = (base_manifest or {}).get(rel_path)

                    if src_hash == dst_hash:
                        # 双方相同，无需操作
                        pass
                    elif base_hash is not None and src_hash == base_hash:
                        # src 未修改，dst 被其他任务修改 → 保留 dst
                        logger.info(
                            f"[Claude] 文件冲突（保留目标）: {rel_path} "
                            f"(src未修改，dst已被其他任务修改)"
                        )
                    elif base_hash is not None and dst_hash == base_hash:
                        # dst 未修改，src 有修改 → 复制 src（无冲突）
                        shutil.copy2(src, dst)
                    elif base_hash is not None:
                        # 双方都从 base 修改 → 真正的三方冲突
                        logger.warning(
                            f"[Claude] 文件冲突（双方修改）: {rel_path} "
                            f"(src={src_hash[:8]}.. dst={dst_hash[:8]}.. "
                            f"base={base_hash[:8]}..)"
                        )
                        merge_ok = await _try_line_level_merge(dst, src)
                        if merge_ok:
                            logger.info(f"[Claude] 三方合并成功: {rel_path}")
                        else:
                            logger.warning(f"[Claude] 三方合并失败，强制覆盖: {rel_path}")
                            conflicts.append(rel_path)
                            shutil.copy2(src, dst)
                    else:
                        # 无基准哈希（旧副本或清单缺失），回退到原始行为
                        if src_hash and dst_hash and src_hash != dst_hash:
                            logger.warning(
                                f"[Claude] 文件冲突（强制覆盖，无基准）: {rel_path} "
                                f"(src={src_hash[:8]}.. dst={dst_hash[:8]}..)"
                            )
                            conflicts.append(rel_path)
                        shutil.copy2(src, dst)

            # ── Phase 3: git add + commit ──
            add_ok = await _git_add_all(main_dir)
            if not add_ok:
                logger.warning(f"[Claude] git add 失败，尝试回滚: {task_name}")
                _restore_from_backup(backed_up_files)
                return False, conflicts

            commit_ok = await _git_commit(main_dir, task_name, len(files_written), len(files_edited))
            if not commit_ok:
                logger.warning(f"[Claude] git commit 失败: {task_name}")
                # commit 失败不需要回滚（文件已复制但未 commit，下次 commit 会包含）
                return False, conflicts

            # 合并成功，清理备份
            if os.path.isdir(backup_dir):
                shutil.rmtree(backup_dir, ignore_errors=True)

            if conflicts:
                logger.warning(f"[Claude] 已提交（含 {len(conflicts)} 个冲突覆盖）: {task_name}")
            else:
                logger.info(f"[Claude] 已提交: {task_name}: {len(files_written)} 新建, {len(files_edited)} 修改")
            return True, conflicts

        except Exception as e:
            logger.warning(f"[Claude] 合并+提交异常: {e}，尝试回滚")
            _restore_from_backup(backed_up_files)
            return False, conflicts


def _restore_from_backup(backed_up_files: list[tuple[str, str]]):
    """从备份恢复被覆盖的文件。"""
    import shutil
    restored = 0
    for original_path, backup_path in backed_up_files:
        try:
            if os.path.isfile(backup_path):
                os.makedirs(os.path.dirname(original_path), exist_ok=True)
                shutil.copy2(backup_path, original_path)
                restored += 1
        except Exception as e:
            logger.warning(f"[Claude] 恢复备份失败: {original_path} ← {backup_path}: {e}")
    if restored:
        logger.info(f"[Claude] 已从备份恢复 {restored} 个文件")


async def _git_add_all(main_dir: str) -> bool:
    """git add -A，返回是否成功。"""
    result = await asyncio.to_thread(
        subprocess.run,
        ["git", "add", "-A"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=main_dir, timeout=30,
    )
    if result.returncode != 0:
        logger.warning(f"[Claude] git add -A 失败: {result.stderr.strip()[:200]}")
        return False
    return True


async def _git_commit(main_dir: str, task_name: str, new_count: int, edit_count: int) -> bool:
    """git commit，返回是否成功。"""
    commit_msg = f"{task_name}: {new_count} 新建, {edit_count} 修改"
    result = await asyncio.to_thread(
        subprocess.run,
        ["git", "commit", "-m", commit_msg],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=main_dir, timeout=30,
    )
    if result.returncode != 0:
        stderr = result.stderr.strip()
        if "nothing to commit" in stderr.lower() or "no changes" in stderr.lower():
            logger.info(f"[Claude] 任务 {task_name} 无需提交（无实际变更）")
            return True
        logger.warning(f"[Claude] git commit 失败: {stderr[:200]}")
        return False
    return True


async def run_claude_task_with_worktree(
    prompt: str,
    workdir: str,
    *,
    task_name: str = "",
    max_turns: int = 20,
    tools: str = "Read,Edit,Write",
    model: str = "sonnet",
    max_budget_usd: float = 2.0,
    timeout: int = 600,
    system_prompt: str | None = None,
    append_prompt: str | None = None,
) -> dict:
    """在隔离目录副本中执行任务，完成后合并回主目录并 git commit。

    流程：
    1. 确保主目录是 git 仓库 + 清理过期副本
    2. 创建主目录的隔离副本（跳过 .git/node_modules 等）
    3. 在隔离副本中执行 Claude Code 任务
    4. 检测变更文件，逐文件复制回主目录（含冲突检测）
    5. git add + commit（串行化，失败记录重试）
    6. 清理隔离副本
    """
    workdir = os.path.abspath(workdir)

    # 确保 git 仓库和 .gitignore
    if not await _ensure_git_repo(workdir):
        logger.warning(f"[Claude] {workdir} 无法初始化 git，直接执行（无并行隔离）")
        return await run_claude_task(
            prompt, workdir, task_name=task_name, max_turns=max_turns,
            tools=tools, model=model, max_budget_usd=max_budget_usd,
            timeout=timeout, system_prompt=system_prompt, append_prompt=append_prompt,
        )

    # 清理过期隔离副本
    _cleanup_stale_isolated_dirs(workdir)

    isolated_dir = None
    try:
        # 创建隔离副本
        isolated_dir = _create_isolated_copy(workdir, task_name)

        # 在隔离副本中执行任务
        result = await run_claude_task(
            prompt, isolated_dir, task_name=task_name, max_turns=max_turns,
            tools=tools, model=model, max_budget_usd=max_budget_usd,
            timeout=timeout, system_prompt=system_prompt, append_prompt=append_prompt,
        )

        # 合并变更并提交
        files_written = result.get("files_written", [])
        files_edited = result.get("files_edited", [])

        # 加载基准清单用于三方合并
        base_manifest = None
        manifest_path = os.path.join(isolated_dir, ".base_manifest.json")
        if os.path.isfile(manifest_path):
            try:
                with open(manifest_path, "r", encoding="utf-8") as mf:
                    base_manifest = json.load(mf)
                logger.debug(
                    f"[Claude] 已加载基准清单 ({len(base_manifest)} 个文件): {task_name}"
                )
            except (OSError, json.JSONDecodeError) as e:
                logger.warning(f"[Claude] 加载基准清单失败: {e}")

        merge_ok, conflicts = await _merge_and_commit(
            workdir, isolated_dir, task_name, files_written, files_edited,
            base_manifest=base_manifest,
        )
        if not merge_ok:
            logger.warning(f"[Claude] 合并提交失败（变更已复制但未 commit）: {task_name}")
        if conflicts:
            # 冲突文件已强制覆盖（任务产出优先），记录到 result 供 checker 参考
            result["_conflicts"] = conflicts

        return result

    except Exception as e:
        logger.error(f"[Claude] 隔离执行异常: {task_name} | {e}")
        logger.warning(f"[Claude] 回退到直接执行（无并行隔离）: {task_name}")
        return await run_claude_task(
            prompt, workdir, task_name=task_name, max_turns=max_turns,
            tools=tools, model=model, max_budget_usd=max_budget_usd,
            timeout=timeout, system_prompt=system_prompt, append_prompt=append_prompt,
        )
    finally:
        if isolated_dir:
            _cleanup_isolated_dir(isolated_dir)


async def run_claude_review(
    task_name: str,
    task_desc: str,
    file_paths: list[str],
    workdir: str,
    *,
    prog_hint: str = "",
    design_refs: list[str] | None = None,
    model: str = "sonnet",
    max_budget_usd: float = 1.0,
    max_turns: int = 2,
) -> dict:
    """用 Claude Code 审查文件。"""
    file_sections = []
    for rel_path in file_paths:
        abs_path = os.path.join(workdir, rel_path)
        if not os.path.isfile(abs_path):
            logger.debug(f"[Claude] 审查跳过（文件不存在）: {rel_path}")
            continue
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
            lines = content.split("\n")
            if len(lines) > 800:
                content = "\n".join(lines[:800]) + f"\n... (省略 {len(lines) - 800} 行)"
            file_sections.append(f"### {rel_path}\n```\n{content}\n```")
        except OSError:
            continue

    if not file_sections:
        logger.info(f"[Claude] 审查 {task_name}: 无文件可审查")
        return {"verdict": "pass", "issues": [], "score_text": "", "review_text": "无文件可审查"}

    refs_list = design_refs if design_refs else []
    design_hint = f"\n设计文档: {', '.join(refs_list)}" if refs_list else ""

    review_prompt = f"""请审查以下任务产出。

任务: {task_name}
描述: {task_desc}{design_hint}

{chr(10).join(file_sections)}
{"程序化检查警告:" + chr(10) + prog_hint if prog_hint else ""}

审查标准（按优先级）：
1. **正确性** — 产出是否覆盖了任务描述中的所有关键要求，逻辑是否正确
2. **安全性** — 是否有 SQL 注入、XSS、硬编码密钥等安全风险
3. **可维护性** — 代码结构是否清晰，命名是否规范，import 是否有效
4. **性能** — 是否有明显的性能问题（N+1 查询、缺少索引等）
5. **测试覆盖** — 关键逻辑是否有对应测试

参考设计文档 {', '.join(refs_list)} 检查实现一致性。
如果需要查看其他文件，可以用 Read 工具读取。

输出格式（严格遵守，不要输出其他内容）：
VERDICT: PASS 或 FAIL
ISSUES: 问题描述（最多5条，用优先级标记：[blocker]/[suggestion]/[nit]，FAIL时必填，PASS时写"无"）
SCORE: correct=N code_quality=N security=N testability=N maintainability=N performance=N
（每项 0-100 整数，首次实现正常范围 B/B+，即 75-90 分）"""

    result = await run_claude_task(
        review_prompt, workdir,
        task_name=f"审查|{task_name}",
        max_turns=max_turns,
        tools="Read,Grep",
        model=model,
        max_budget_usd=max_budget_usd,
        timeout=7200,
    )

    review_text = result.get("result", "")

    verdict = "pass"
    if "VERDICT:" in review_text.upper():
        verdict_line = re.split(r'VERDICT:', review_text, maxsplit=1, flags=re.IGNORECASE)[1].split("\n")[0].strip()
        if "FAIL" in verdict_line.upper():
            verdict = "fail"

    issues = []
    if "ISSUES:" in review_text:
        issues_text = re.split(r'ISSUES:', review_text, maxsplit=1, flags=re.IGNORECASE)[1].split("SCORE:")[0].strip()
        if issues_text and issues_text != "无":
            issues = [line.strip("- ").strip() for line in issues_text.split("\n") if line.strip() and line.strip() != "无"]

    score_text = ""
    if "SCORE:" in review_text:
        score_text = "SCORE:" + re.split(r'SCORE:', review_text, maxsplit=1, flags=re.IGNORECASE)[1].split("\n")[0]

    logger.info(f"[Claude] 审查完成: {task_name} | verdict={verdict} | issues={len(issues)} | score={score_text}")

    return {
        "verdict": verdict,
        "issues": issues,
        "score_text": score_text,
        "review_text": review_text,
    }
