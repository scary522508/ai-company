"""冲突分析节点 - 分析新旧需求之间的冲突"""
import json
import logging

from app.core.claude_runner import run_claude_task

logger = logging.getLogger(__name__)


async def analyze_conflicts(
    old_requirement: str,
    new_requirement: str,
    tasks: list[dict],
    db=None,  # deprecated: 保留参数兼容性，函数内部不再使用
    workdir: str = "",
) -> dict:
    """
    分析新需求与现有任务之间的冲突。
    返回:
        {
            "has_conflicts": bool,
            "conflicts": [{"task_name": str, "reason": str}],
            "new_tasks": [{"name": str, "description": str, "role_key": str, "depends_on": list}],
            "summary": str,
        }
    """
    task_lines = []
    for t in tasks:
        status = t.get("status", "unknown")
        task_lines.append(f"- {t['name']} ({t.get('role_key', '?')}): {status}")

    task_summary = "\n".join(task_lines) if task_lines else "暂无任务"

    prompt = f"""你是一位资深项目分析师。你的任务是分析新旧需求之间的差异，找出与现有任务的冲突。

## 原有需求
{old_requirement}

## 新增/变更需求
{new_requirement}

## 当前任务列表
{task_summary}

请分析新增需求与现有任务的冲突。

输出以下 JSON（不要输出任何其他内容，不要用 markdown 代码块）：
{{
    "has_conflicts": true或false,
    "conflicts": [{{"task_name": "任务名", "reason": "冲突原因"}}],
    "new_tasks": [{{"name": "任务名", "description": "描述", "role_key": "角色key", "depends_on": []}}],
    "summary": "冲突分析总结（1-2句话）"
}}

注意：
- conflicts 只列出与新需求矛盾、需要停止或重新执行的任务
- new_tasks 列出新需求引入的、需要新增的任务
- depends_on 中填写依赖的任务名称
- role_key 可选: backend_dev, frontend_dev, qa_engineer, product_manager, architect, devops_writer
- 如果没有冲突，has_conflicts 设为 false，conflicts 为空数组"""

    try:
        result = await run_claude_task(
            prompt,
            workdir if workdir else ".",
            task_name="冲突分析",
            max_turns=1,
            tools="",
            max_budget_usd=0.3,
            timeout=7200,
        )

        text = result.get("result", "").strip()

        # Claude 返回错误/超时时直接返回空分析
        if result.get("is_error", False) or len(text) < 10:
            logger.warning(f"[冲突分析] Claude 调用失败: {text[:200]}")
            return {
                "has_conflicts": False,
                "conflicts": [],
                "new_tasks": [],
                "summary": "（Claude Code 执行异常，无法分析冲突）",
            }

        logger.info(f"[冲突分析] 完成, 耗费 ${result.get('cost_usd', 0):.4f}")

        # 尝试解析 JSON
        if text.startswith("```"):
            text = text.split("\n", 1)[1] if "\n" in text else text[3:]
            if text.endswith("```"):
                text = text[:-3]

        parsed = json.loads(text)
        return {
            "has_conflicts": bool(parsed.get("has_conflicts", False)),
            "conflicts": parsed.get("conflicts", []),
            "new_tasks": parsed.get("new_tasks", []),
            "summary": parsed.get("summary", ""),
        }
    except (json.JSONDecodeError, Exception) as e:
        logger.warning(f"[冲突分析] 解析失败: {e}")
        return {
            "has_conflicts": False,
            "conflicts": [],
            "new_tasks": [],
            "summary": f"分析失败: {str(e)[:100]}",
        }
