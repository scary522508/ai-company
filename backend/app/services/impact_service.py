"""文件变更影响分析服务。

从已完成任务的 execution_report 构建 文件→任务 索引，
支持单文件/批量/传递影响分析。
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.task import Task, TaskDependency


def _extract_files_from_report(report: dict | None) -> tuple[list[str], list[str]]:
    """从 execution_report 提取 files_written 和 files_edited。"""
    if not report or not isinstance(report, dict):
        return [], []
    return report.get("files_written", []), report.get("files_edited", [])


def _extract_files_from_result(result: str | None) -> list[str]:
    """从任务 result 文本中提取文件路径（<<<FILE:>>> 和 <<<EDIT:>>> 标记）。"""
    import re
    if not result:
        return []
    return re.findall(r'<<<(?:FILE|EDIT):(.+?)>>>', result)


async def build_file_impact_index(db: AsyncSession, company_id: int) -> dict[str, list[dict]]:
    """构建 文件路径→任务列表 索引。

    Returns:
        {file_path: [{"task_name": str, "task_id": int, "status": str, "role_key": str}]}
    """
    result = await db.execute(
        select(Task).where(
            Task.company_id == company_id,
            Task.status == "done",
        )
    )
    done_tasks = list(result.scalars().all())

    index: dict[str, list[dict]] = {}
    for task in done_tasks:
        files_written, files_edited = _extract_files_from_report(task.execution_report)
        # 如果 execution_report 没有文件信息，从 result 文本提取
        if not files_written and not files_edited and task.result:
            all_files = _extract_files_from_result(task.result)
            files_written = all_files

        all_files = list(set(files_written + files_edited))
        for fp in all_files:
            # 标准化路径
            normalized = fp.replace("\\", "/")
            if normalized not in index:
                index[normalized] = []
            index[normalized].append({
                "task_name": task.name,
                "task_id": task.id,
                "status": task.status,
                "role_key": task.role_key,
            })

    return index


async def analyze_file_impact(
    db: AsyncSession,
    company_id: int,
    changed_file: str,
) -> dict:
    """分析单个文件变更的影响。

    Returns:
        {
            "changed_file": str,
            "affected_tasks": [...],      # 直接修改过该文件的任务
            "dependent_tasks": [...],     # 依赖上述任务的下游任务
            "suggested_actions": [...],   # 建议操作
        }
    """
    normalized = changed_file.replace("\\", "/")
    index = await build_file_impact_index(db, company_id)

    # 直接受影响的任务
    affected_entries = index.get(normalized, [])
    affected_tasks = []
    affected_task_ids: set[int] = set()
    for entry in affected_entries:
        affected_tasks.append({
            "task_name": entry["task_name"],
            "status": entry["status"],
            "role_key": entry["role_key"],
            "files_written": [],
            "files_edited": [normalized],
        })
        affected_task_ids.add(entry["task_id"])

    # 查找下游依赖任务
    if not affected_task_ids:
        return {
            "changed_file": normalized,
            "affected_tasks": [],
            "dependent_tasks": [],
            "suggested_actions": ["该文件未被任何已完成的任务引用"],
        }

    dep_result = await db.execute(
        select(TaskDependency).where(
            TaskDependency.depends_on.in_(affected_task_ids)
        )
    )
    deps = dep_result.scalars().all()
    downstream_ids = {d.task_id for d in deps}

    dependent_tasks = []
    if downstream_ids:
        task_result = await db.execute(
            select(Task).where(Task.id.in_(downstream_ids))
        )
        for task in task_result.scalars().all():
            dependent_tasks.append({
                "task_name": task.name,
                "status": task.status,
                "role_key": task.role_key,
            })

    # 生成建议
    actions = []
    if affected_tasks:
        actions.append(f"检查 {len(affected_tasks)} 个直接修改该文件的任务是否需要更新")
    if dependent_tasks:
        pending_deps = [t for t in dependent_tasks if t["status"] in ("pending", "ready", "running")]
        if pending_deps:
            actions.append(f"{len(pending_deps)} 个下游任务尚未完成，可能需要更新上下文")
        done_deps = [t for t in dependent_tasks if t["status"] == "done"]
        if done_deps:
            actions.append(f"{len(done_deps)} 个下游任务已完成，考虑重新检查其输出")
    if not actions:
        actions.append("未发现直接影响")

    return {
        "changed_file": normalized,
        "affected_tasks": affected_tasks,
        "dependent_tasks": dependent_tasks,
        "suggested_actions": actions,
    }


async def analyze_batch_impact(
    db: AsyncSession,
    company_id: int,
    changed_files: list[str],
) -> list[dict]:
    """批量分析多个文件变更的影响。只构建一次索引。"""
    index = await build_file_impact_index(db, company_id)
    results = []
    for fp in changed_files:
        result = await _analyze_file_impact_with_index(db, company_id, fp, index)
        results.append(result)
    return results


async def _analyze_file_impact_with_index(
    db: AsyncSession,
    company_id: int,
    changed_file: str,
    index: dict[str, list[dict]],
) -> dict:
    """使用预构建索引分析单文件影响（内部函数）。"""
    normalized = changed_file.replace("\\", "/")

    affected_entries = index.get(normalized, [])
    affected_tasks = []
    affected_task_ids: set[int] = set()
    for entry in affected_entries:
        affected_tasks.append({
            "task_name": entry["task_name"],
            "status": entry["status"],
            "role_key": entry["role_key"],
            "files_written": [],
            "files_edited": [normalized],
        })
        affected_task_ids.add(entry["task_id"])

    if not affected_task_ids:
        return {
            "changed_file": normalized,
            "affected_tasks": [],
            "dependent_tasks": [],
            "suggested_actions": ["该文件未被任何已完成的任务引用"],
        }

    dep_result = await db.execute(
        select(TaskDependency).where(
            TaskDependency.depends_on.in_(affected_task_ids)
        )
    )
    deps = dep_result.scalars().all()
    downstream_ids = {d.task_id for d in deps}

    dependent_tasks = []
    if downstream_ids:
        task_result = await db.execute(
            select(Task).where(Task.id.in_(downstream_ids))
        )
        for task in task_result.scalars().all():
            dependent_tasks.append({
                "task_name": task.name,
                "status": task.status,
                "role_key": task.role_key,
            })

    actions = []
    if affected_tasks:
        actions.append(f"检查 {len(affected_tasks)} 个直接修改该文件的任务是否需要更新")
    if dependent_tasks:
        pending_deps = [t for t in dependent_tasks if t["status"] in ("pending", "ready", "running")]
        if pending_deps:
            actions.append(f"{len(pending_deps)} 个下游任务尚未完成，可能需要更新上下文")
        done_deps = [t for t in dependent_tasks if t["status"] == "done"]
        if done_deps:
            actions.append(f"{len(done_deps)} 个下游任务已完成，考虑重新检查其输出")
    if not actions:
        actions.append("未发现直接影响")

    return {
        "changed_file": normalized,
        "affected_tasks": affected_tasks,
        "dependent_tasks": dependent_tasks,
        "suggested_actions": actions,
    }


async def detect_cascade_impact(
    db: AsyncSession,
    company_id: int,
    changed_file: str,
    depth: int = 2,
) -> list[dict]:
    """传递影响分析：文件→任务→任务输出的文件→下游任务。

    Args:
        depth: 传递深度（默认 2 层）

    Returns:
        按层级排列的影响分析结果列表
    """
    layers: list[dict] = []
    visited_files: set[str] = set()
    current_files = {changed_file.replace("\\", "/")}

    for level in range(depth):
        if not current_files:
            break

        next_files: set[str] = set()
        for fp in current_files:
            if fp in visited_files:
                continue
            visited_files.add(fp)

            impact = await analyze_file_impact(db, company_id, fp)
            impact["level"] = level + 1
            layers.append(impact)

            # 收集受影响任务的输出文件作为下一层
            for task_entry in impact["affected_tasks"]:
                task_result = await db.execute(
                    select(Task).where(
                        Task.company_id == company_id,
                        Task.name == task_entry["task_name"],
                    )
                )
                task = task_result.scalar_one_or_none()
                if task:
                    files_written, files_edited = _extract_files_from_report(task.execution_report)
                    for output_fp in set(files_written + files_edited):
                        normalized = output_fp.replace("\\", "/")
                        if normalized not in visited_files and normalized != fp:
                            next_files.add(normalized)

        current_files = next_files

    return layers
