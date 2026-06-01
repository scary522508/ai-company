"""
Bash 工具 - Agent 可以在项目工作目录下执行 shell 命令
"""
import subprocess
import os
import sys
import shutil
from langchain_core.tools import tool
from app.core.tools.sandbox import resolve_path

# 禁止执行的命令模式
BLOCKED_COMMANDS = [
    "rm -rf /",
    "rm -rf /*",
    "mkfs",
    "dd if=",
    ":(){ :|:& };:",  # fork bomb
    "chmod -R 777 /",
    "chown -R",
    "shutdown",
    "reboot",
    "halt",
    "poweroff",
    "init 0",
    "init 6",
]

MAX_OUTPUT_CHARS = 30000
MAX_TIMEOUT = 120  # 秒


def _find_bash() -> str | None:
    """查找可用的 bash 可执行文件（Windows 上优先用 Git Bash）。"""
    if sys.platform != "win32":
        return None  # Linux/macOS 默认 shell=True 即可
    # Git Bash
    git_bash = shutil.which("bash")
    if git_bash:
        return git_bash
    # 常见 Git for Windows 路径
    for candidate in [
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Git", "bin", "bash.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Git", "bin", "bash.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Git", "bin", "bash.exe"),
    ]:
        if os.path.isfile(candidate):
            return candidate
    return None


@tool
def bash_execute(command: str, timeout: int = 30) -> str:
    """在项目工作目录下执行 shell 命令。
    Args:
        command: 要执行的 shell 命令
        timeout: 超时时间（秒），最大 120 秒
    """
    # 安全检查
    for blocked in BLOCKED_COMMANDS:
        if blocked in command:
            return f"Error: 命令被安全策略阻止: 包含 '{blocked}'"

    timeout = min(max(timeout, 1), MAX_TIMEOUT)

    workdir = resolve_path(".")
    if not workdir or not os.path.isdir(workdir):
        return f"Error: 工作目录不存在: {workdir}"

    try:
        # Windows 上用 Git Bash 执行 Unix 命令，其他平台用默认 shell
        bash_exe = _find_bash() if sys.platform == "win32" else None
        if bash_exe:
            result = subprocess.run(
                [bash_exe, "-c", command],
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=workdir,
                encoding="utf-8",
                errors="replace",
            )
        else:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=workdir,
                shell=True,
                encoding="utf-8",
                errors="replace",
            )

        result_parts = []
        if result.stdout:
            result_parts.append(result.stdout)
        if result.stderr:
            result_parts.append(f"[STDERR]\n{result.stderr}")
        if result.returncode != 0:
            result_parts.append(f"[Exit code: {result.returncode}]")

        full_result = "\n".join(result_parts)

        if len(full_result) > MAX_OUTPUT_CHARS:
            full_result = full_result[:MAX_OUTPUT_CHARS] + f"\n\n... (输出过大，已截断，共 {len(full_result)} 字符)"

        return full_result if full_result else "(命令执行完毕，无输出)"

    except subprocess.TimeoutExpired:
        return f"Error: 命令执行超时 ({timeout}s)"
    except Exception as e:
        return f"Error executing command: {e}"


def register():
    """注册 bash 工具到注册表"""
    from app.core.tools.registry import register_tools
    register_tools("bash_tools", [bash_execute])
