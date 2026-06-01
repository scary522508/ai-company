"""调试脚本：测试不同模型在 Claude Code CLI 中的 Edit/Bash/Write 权限情况。

用法:
  cd backend
  python scripts/debug_claude_permissions.py                    # 测试默认模型 (sonnet)
  python scripts/debug_claude_permissions.py --model glm-5.1    # 测试指定模型
  python scripts/debug_claude_permissions.py --all              # 测试所有配置的模型
  python scripts/debug_claude_permissions.py --verbose          # 显示完整 stdout/stderr

输出:
  - 每个工具（Write/Edit/Bash）的调用结果
  - permission_denials 详情
  - 实际创建/修改的文件列表
  - 完整 JSON 原始输出（--verbose 模式）
"""

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

# ── Claude Code CLI 探测（与 claude_runner.py 一致）──

def _probe_nvm():
    nvm_home = os.environ.get("NVM_HOME", "")
    if nvm_home:
        for base in (nvm_home, os.path.dirname(nvm_home)):
            candidate = os.path.join(base, "node_modules", "@anthropic-ai", "claude-code", "cli.js")
            if os.path.isfile(candidate):
                return candidate
    return None


def _probe_fnm():
    fnm_home = os.environ.get("FNM_HOME", "")
    if fnm_home:
        candidate = os.path.join(fnm_home, "node_modules", "@anthropic-ai", "claude-code", "cli.js")
        if os.path.isfile(candidate):
            return candidate
    return None


def _probe_node_parent(node_exe):
    if not node_exe:
        return None
    node_dir = os.path.dirname(os.path.abspath(node_exe))
    candidate = os.path.normpath(os.path.join(node_dir, "..", "node_modules", "@anthropic-ai", "claude-code", "cli.js"))
    if os.path.isfile(candidate):
        return candidate
    return None


def _probe_npm_root():
    try:
        result = subprocess.run(
            ["npm", "root", "-g"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
        )
        if result.returncode == 0 and result.stdout.strip():
            candidate = os.path.join(result.stdout.strip(), "@anthropic-ai", "claude-code", "cli.js")
            if os.path.isfile(candidate):
                return candidate
    except Exception:
        pass
    return None


_node_exe = os.environ.get("NODE_EXE", "")
if not _node_exe:
    try:
        import shutil as _shutil
        found = _shutil.which("node")
        if found:
            _node_exe = found
    except Exception:
        pass

_claude_cli_js = os.environ.get("CLAUDE_CODE_CLI", "")
if not _claude_cli_js and _node_exe:
    for probe_func in [_probe_nvm, _probe_fnm, lambda: _probe_node_parent(_node_exe), _probe_npm_root]:
        candidate = probe_func()
        if candidate:
            _claude_cli_js = candidate
            break


def _find_git_bash():
    import shutil
    explicit = os.environ.get("CLAUDE_CODE_GIT_BASH_PATH", "")
    if explicit and os.path.isfile(explicit):
        return explicit
    git_exe = shutil.which("git")
    if git_exe:
        git_dir = os.path.dirname(os.path.abspath(git_exe))
        # Git for Windows 可能位于 Git/mingw64/bin/ 或 Git/bin/ 或 Git/cmd/
        git_root = os.path.dirname(git_dir)
        git_root2 = os.path.dirname(git_root)  # Git/mingw64/bin → Git/mingw64 → Git
        for candidate in (
            os.path.join(git_dir, "bash.exe"),
            os.path.join(git_root, "bin", "bash.exe"),
            os.path.join(git_root, "bash.exe"),
            os.path.join(git_root2, "bin", "bash.exe"),
            os.path.join(git_root2, "usr", "bin", "bash.exe"),
            os.path.join(git_root2, "bash.exe"),
        ):
            if os.path.isfile(candidate):
                return candidate
    return None


def _get_env():
    env = os.environ.copy()
    if not env.get("CLAUDE_CODE_GIT_BASH_PATH"):
        bash_path = _find_git_bash()
        if bash_path:
            env["CLAUDE_CODE_GIT_BASH_PATH"] = bash_path
    return env


# ── 测试用 prompt ──

TEST_PROMPT_WRITE = """请用 Write 工具创建文件 test_write.txt，内容为 "Hello from {model}"。完成后列出你使用的所有工具。"""

TEST_PROMPT_EDIT = """请执行以下步骤：
1. 用 Read 工具读取文件 test_edit.txt（文件已存在）
2. 用 Edit 工具将文件中的 "PLACEHOLDER" 替换为 "EDITED_BY_{model}"
3. 完成后列出你使用的所有工具。"""

TEST_PROMPT_BASH = """请用 Bash 工具执行命令: echo "Hello from {model} via bash" > test_bash.txt
然后用 Bash 工具执行: cat test_bash.txt
完成后列出你使用的所有工具。"""

TEST_PROMPT_ALL = """请依次执行以下操作：
1. 用 Write 工具创建文件 test_all.txt，内容为 "model={model}, time=now"
2. 用 Bash 工具执行命令: echo "bash works" >> test_all.txt && cat test_all.txt
3. 用 Edit 工具编辑文件 test_all.txt，将 "now" 替换为 "edited"
完成后列出你使用的所有工具及每个工具的调用结果。"""


# ── 核心测试函数 ──

def _safe_print(text: str):
    """安全输出 UTF-8 文本，兼容 Windows GBK 控制台。"""
    sys.stdout.buffer.write((text + "\n").encode("utf-8", errors="replace"))
    sys.stdout.buffer.flush()


def _parse_stream_json(stdout_text: str) -> list[dict]:
    """解析 stream-json 输出，返回事件列表。"""
    events = []
    for line in stdout_text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            events.append({"type": "raw", "text": line})
    return events


def _print_interaction_log(events: list[dict]):
    """逐轮打印完整交互日志：模型思考 → 工具调用 → 工具返回。"""
    turn_num = 0
    tool_results_pending = {}  # tool_use_id → tool_info, 用于匹配结果

    for i, event in enumerate(events):
        etype = event.get("type", "")

        # ── 模型消息（包含文本 + 工具调用）──
        if etype == "assistant":
            turn_num += 1
            _safe_print(f"\n{'─'*60}")
            _safe_print(f"  🔄 Turn {turn_num} — 模型响应")
            _safe_print(f"{'─'*60}")

            message = event.get("message", {})
            content_blocks = message.get("content", [])

            for block in content_blocks:
                if isinstance(block, dict):
                    btype = block.get("type", "")

                    # 文本内容（模型思考/回复）
                    if btype == "text":
                        text = block.get("text", "")
                        if text.strip():
                            # 缩进显示
                            for line in text[:1500].splitlines():
                                _safe_print(f"    {line}")
                            if len(text) > 1500:
                                _safe_print(f"    ... (共 {len(text)} 字符)")

                    # 工具调用
                    elif btype == "tool_use":
                        tool_name = block.get("name", "?")
                        tool_id = block.get("id", "")
                        tool_input = block.get("input", {})
                        _safe_print(f"\n    🔧 调用工具: {tool_name}")
                        if tool_input:
                            for k, v in tool_input.items():
                                val = str(v)
                                if len(val) > 500:
                                    val = val[:500] + f"... (共 {len(val)} 字符)"
                                _safe_print(f"       {k}: {val}")
                        else:
                            _safe_print(f"       (无参数)")

                        # 记录待匹配的工具调用
                        tool_results_pending[tool_id] = {"name": tool_name, "index": i}

        # ── 工具执行结果 ──
        elif etype == "tool_result":
            # stream-json 中 tool_result 可能嵌套在 content 数组里
            result_content = event.get("content", "")
            tool_use_id = event.get("tool_use_id", "")
            is_error = event.get("is_error", False)

            pending = tool_results_pending.pop(tool_use_id, None)
            tool_label = pending["name"] if pending else "?"
            status = "❌ 错误" if is_error else "✅ 成功"
            _safe_print(f"\n    📤 工具返回 [{tool_label}]: {status}")

            if isinstance(result_content, str):
                text = result_content
            elif isinstance(result_content, list):
                # 可能是 content block 数组
                parts = []
                for block in result_content:
                    if isinstance(block, dict):
                        parts.append(block.get("text", str(block)))
                    else:
                        parts.append(str(block))
                text = "\n".join(parts)
            else:
                text = str(result_content)

            if text.strip():
                for line in text[:800].splitlines():
                    _safe_print(f"       {line}")
                if len(text) > 800:
                    _safe_print(f"       ... (共 {len(text)} 字符)")

        # ── 权限拒绝事件 ──
        elif etype == "permission_denial":
            tool_name = event.get("tool_name", "?")
            tool_input = event.get("tool_input", {})
            _safe_print(f"\n    🚫 权限拒绝: {tool_name}")
            if tool_input:
                for k, v in tool_input.items():
                    _safe_print(f"       {k}: {str(v)[:300]}")

        # ── 最终结果 ──
        elif etype == "result":
            _safe_print(f"\n{'='*60}")
            _safe_print(f"  📋 最终结果")
            _safe_print(f"{'='*60}")
            _safe_print(f"  subtype: {event.get('subtype', '?')}")
            _safe_print(f"  stop_reason: {event.get('stop_reason', '?')}")
            _safe_print(f"  terminal_reason: {event.get('terminal_reason', '?')}")
            _safe_print(f"  is_error: {event.get('is_error', False)}")
            _safe_print(f"  num_turns: {event.get('num_turns', 0)}")
            _safe_print(f"  cost: ${event.get('total_cost_usd', 0):.4f}")
            _safe_print(f"  session_id: {event.get('session_id', '?')}")

            result_text = event.get("result", "")
            if result_text:
                _safe_print(f"\n  --- 模型最终输出 ---")
                for line in result_text[:1000].splitlines():
                    _safe_print(f"  {line}")
                if len(result_text) > 1000:
                    _safe_print(f"  ... (共 {len(result_text)} 字符)")

            errors = event.get("errors", [])
            if errors:
                _safe_print(f"\n  errors:")
                for err in errors:
                    _safe_print(f"    - {err}")

            perm_denials = event.get("permission_denials", [])
            if perm_denials:
                _safe_print(f"\n  permission_denials ({len(perm_denials)}):")
                for pd in perm_denials:
                    if isinstance(pd, dict):
                        _safe_print(f"    - tool={pd.get('tool_name', '?')}")
                        ti = pd.get("tool_input", {})
                        if ti:
                            for k, v in ti.items():
                                _safe_print(f"      {k}: {str(v)[:200]}")

        # ── 其他事件（init, system 等）──
        elif etype not in ("raw",):
            # 简要显示未知事件类型
            _safe_print(f"  [event] type={etype}")


async def run_claude_test(model: str, prompt: str, workdir: str, tools: str = "Read,Edit,Write,Bash",
                          max_turns: int = 5, timeout: int = 180, verbose: bool = False):
    """运行单个测试用例，返回详细结果。使用 stream-json 捕获完整交互过程。"""

    node_bin = _node_exe or "node"
    if not _claude_cli_js:
        return {"error": "Claude Code CLI 未找到"}

    cmd = [
        node_bin, _claude_cli_js, "-p",
        "--output-format", "stream-json",
        "--verbose",
        "--no-session-persistence",
        "--dangerously-skip-permissions",
        "--allowedTools", "Bash",
        "--max-turns", str(max_turns),
        "--max-budget-usd", "0.5",
        "--tools", tools,
        "--model", model,
    ]

    env = _get_env()

    _safe_print(f"\n{'='*70}")
    _safe_print(f"模型: {model}")
    _safe_print(f"工具: {tools}")
    _safe_print(f"工作目录: {workdir}")
    _safe_print(f"命令: {' '.join(cmd)}")
    _safe_print(f"{'='*70}")

    kwargs = dict(
        input=prompt,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=workdir,
        env=env,
        timeout=timeout,
    )
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

    start = time.monotonic()
    try:
        proc = await asyncio.to_thread(subprocess.run, cmd, **kwargs)
    except subprocess.TimeoutExpired:
        elapsed = int((time.monotonic() - start) * 1000)
        _safe_print(f"  [TIMEOUT] 超过 {timeout} 秒")
        return {"model": model, "status": "timeout", "duration_ms": elapsed}
    except Exception as e:
        _safe_print(f"  [ERROR] 进程启动失败: {e}")
        return {"model": model, "status": "error", "error": str(e)}

    duration_ms = int((time.monotonic() - start) * 1000)
    stdout_text = (proc.stdout or "").strip()
    stderr_text = (proc.stderr or "").strip()

    _safe_print(f"  exit_code: {proc.returncode}")
    _safe_print(f"  duration: {duration_ms}ms")
    _safe_print(f"  stdout_len: {len(stdout_text)}")
    _safe_print(f"  stderr_len: {len(stderr_text)}")

    if stderr_text:
        _safe_print(f"\n  --- stderr (前1000字符) ---")
        for line in stderr_text[:1000].splitlines():
            _safe_print(f"  {line}")

    if not stdout_text:
        _safe_print(f"  [ERROR] stdout 为空")
        return {"model": model, "status": "empty_stdout", "exit_code": proc.returncode,
                "stderr": stderr_text[:500], "duration_ms": duration_ms}

    # 解析 stream-json
    events = _parse_stream_json(stdout_text)
    _safe_print(f"\n  收到 {len(events)} 个事件，开始打印交互日志...")

    # 打印完整交互日志
    _print_interaction_log(events)

    # 从 result 事件中提取摘要
    result_event = None
    for evt in events:
        if evt.get("type") == "result":
            result_event = evt
            break

    if result_event is None:
        # 没有 result 事件，可能是解析失败
        _safe_print(f"\n  [WARN] 未找到 result 事件，输出原始 stream-json 前 2000 字符:")
        _safe_print(stdout_text[:2000])
        return {"model": model, "status": "no_result_event", "duration_ms": duration_ms,
                "num_events": len(events)}

    # 检查文件变化
    _safe_print(f"\n  --- 文件变化 ---")
    for fname in sorted(os.listdir(workdir)):
        fpath = os.path.join(workdir, fname)
        if os.path.isfile(fpath) and not fname.startswith("."):
            size = os.path.getsize(fpath)
            try:
                with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
            except Exception:
                content = "(无法读取)"
            _safe_print(f"  {fname} ({size} bytes): {content[:200]}")

    # verbose 模式输出原始 stream-json
    if verbose:
        _safe_print(f"\n  --- 原始 stream-json ---")
        _safe_print(stdout_text)

    return {
        "model": model,
        "status": "success" if not result_event.get("is_error") else "error",
        "subtype": result_event.get("subtype", "?"),
        "stop_reason": result_event.get("stop_reason", "?"),
        "terminal_reason": result_event.get("terminal_reason", "?"),
        "num_turns": result_event.get("num_turns", 0),
        "cost": result_event.get("total_cost_usd", 0),
        "permission_denials": len(result_event.get("permission_denials", [])),
        "denial_details": [
            pd.get("tool_name", "?") if isinstance(pd, dict) else str(pd)
            for pd in result_event.get("permission_denials", [])
        ],
        "result_len": len(result_event.get("result", "")),
        "duration_ms": duration_ms,
        "exit_code": proc.returncode,
    }


async def main():
    parser = argparse.ArgumentParser(description="调试 Claude Code CLI 工具权限")
    parser.add_argument("--model", default="sonnet", help="要测试的模型 (默认 sonnet)")
    parser.add_argument("--all", action="store_true", help="测试所有模型")
    parser.add_argument("--test", choices=["write", "edit", "bash", "all"], default="all",
                        help="测试用例 (默认 all)")
    parser.add_argument("--workdir", default="", help="指定工作目录（默认临时目录）")
    parser.add_argument("--max-turns", type=int, default=5, help="最大轮次 (默认 5)")
    parser.add_argument("--timeout", type=int, default=60, help="超时秒数 (默认 60)")
    parser.add_argument("--verbose", action="store_true", help="显示完整 JSON 输出")
    args = parser.parse_args()

    models = ["sonnet", "glm-5.1", "glm-5.1"] if args.all else [args.model]

    print("=" * 70)
    print("Claude Code CLI 权限调试工具")
    print(f"Node: {_node_exe or '(未找到)'}")
    print(f"CLI:  {_claude_cli_js or '(未找到)'}")
    print(f"Git Bash: {_find_git_bash() or '(未找到)'}")
    print(f"模型: {models}")
    print(f"测试: {args.test}")
    print("=" * 70)

    if not _claude_cli_js:
        print("\n错误: Claude Code CLI 未找到！请设置 CLAUDE_CODE_CLI 环境变量。")
        sys.exit(1)

    results = []

    for model in models:
        # 为每个模型创建独立的临时工作目录
        if args.workdir:
            workdir = os.path.abspath(args.workdir)
            os.makedirs(workdir, exist_ok=True)
            cleanup = False
        else:
            workdir = tempfile.mkdtemp(prefix=f"claude_debug_{model.replace('-', '_')}_")
            cleanup = True

        # 创建 .claude/settings.local.json 允许所有工具
        claude_settings_dir = os.path.join(workdir, ".claude")
        os.makedirs(claude_settings_dir, exist_ok=True)
        settings_path = os.path.join(claude_settings_dir, "settings.local.json")
        with open(settings_path, "w", encoding="utf-8") as f:
            json.dump({
                "permissions": {
                    "allow": ["Bash", "Edit", "Write", "Read", "Glob", "Grep"]
                }
            }, f, indent=2)

        print(f"\n\n{'#'*70}")
        print(f"# 测试模型: {model}")
        print(f"# 工作目录: {workdir}")
        print(f"{'#'*70}")

        # 选择 prompt
        if args.test == "write":
            prompt = TEST_PROMPT_WRITE.format(model=model)
        elif args.test == "edit":
            # 预创建编辑目标文件
            edit_file = os.path.join(workdir, "test_edit.txt")
            with open(edit_file, "w", encoding="utf-8") as f:
                f.write("This is a PLACEHOLDER text for testing Edit tool.\n")
            prompt = TEST_PROMPT_EDIT.format(model=model)
        elif args.test == "bash":
            prompt = TEST_PROMPT_BASH.format(model=model)
        else:
            prompt = TEST_PROMPT_ALL.format(model=model)

        result = await run_claude_test(
            model=model,
            prompt=prompt,
            workdir=workdir,
            tools="Read,Edit,Write,Bash",
            max_turns=args.max_turns,
            timeout=args.timeout,
            verbose=args.verbose,
        )
        results.append(result)

        # 清理（仅清理临时目录）
        if cleanup:
            try:
                shutil.rmtree(workdir, ignore_errors=True)
            except Exception:
                pass

    # ── 汇总 ──
    print(f"\n\n{'='*70}")
    print("汇总结果")
    print(f"{'='*70}")
    print(f"{'模型':<20} {'状态':<12} {'轮次':>4} {'拒绝次数':>6} {'拒绝工具':<30} {'费用':>8} {'耗时ms':>8}")
    print("-" * 100)
    for r in results:
        model = r.get("model", "?")
        status = r.get("status", "?")
        turns = r.get("num_turns", 0)
        denials = r.get("permission_denials", 0)
        denial_tools = ", ".join(set(r.get("denial_details", []))) or "无"
        cost = r.get("cost", 0)
        dur = r.get("duration_ms", 0)
        print(f"{model:<20} {status:<12} {turns:>4} {denials:>6} {denial_tools:<30} ${cost:>7.4f} {dur:>8}")

    # 判断结论
    print(f"\n{'='*70}")
    has_denials = any(r.get("permission_denials", 0) > 0 for r in results)
    if has_denials:
        print("结论: 存在权限拒绝！以下是详情：")
        for r in results:
            if r.get("permission_denials", 0) > 0:
                print(f"  模型 {r['model']}: {r['permission_denials']} 次拒绝, 工具: {r.get('denial_details', [])}")
    else:
        print("结论: 所有模型均无权限拒绝，工具调用正常。")

    no_output = [r for r in results if r.get("num_turns", 0) <= 1 and r.get("result_len", 0) < 50]
    if no_output:
        print("\n警告: 以下模型疑似无响应（1轮且输出<50字符）：")
        for r in no_output:
            print(f"  模型 {r['model']}: {r.get('num_turns', 0)} 轮, result_len={r.get('result_len', 0)}")


if __name__ == "__main__":
    asyncio.run(main())
