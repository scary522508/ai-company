from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
import json as _json
from app.models.task import Task, TaskDependency


async def list_tasks(db: AsyncSession, company_id: int, status: str | None = None) -> list[dict]:
    query = select(Task).where(Task.company_id == company_id).order_by(Task.created_at)
    if status:
        query = query.where(Task.status == status)
    result = await db.execute(query)
    tasks = list(result.scalars().all())

    if not tasks:
        return []

    task_ids = [t.id for t in tasks]
    dep_result = await db.execute(
        select(TaskDependency).where(TaskDependency.task_id.in_(task_ids))
    )
    deps = dep_result.scalars().all()
    dep_map: dict[int, list[int]] = {tid: [] for tid in task_ids}
    for dep in deps:
        dep_map[dep.task_id].append(dep.depends_on)

    return [
        {
            "id": t.id,
            "company_id": t.company_id,
            "parent_task_id": t.parent_task_id,
            "assigned_agent_id": t.assigned_agent_id,
            "role_key": t.role_key,
            "name": t.name,
            "description": t.description,
            "status": t.status,
            "result": t.result,
            "error_message": t.error_message,
            "priority": t.priority,
            "iteration_count": t.iteration_count,
            "max_iterations": t.max_iterations,
            "retry_count": t.retry_count if hasattr(t, "retry_count") else 0,
            "max_retries": t.max_retries if hasattr(t, "max_retries") else 2,
            "feedback": t.feedback if hasattr(t, "feedback") else None,
            "execution_report": t.execution_report if hasattr(t, "execution_report") else None,
            "error_type": t.error_type if hasattr(t, "error_type") else None,
            "quality_score": t.quality_score if hasattr(t, "quality_score") else None,
            "task_type": t.task_type if hasattr(t, "task_type") else "business",
            "open_findings": t.open_findings if hasattr(t, "open_findings") else None,
            "design_refs": _json.loads(t.design_refs) if hasattr(t, "design_refs") and t.design_refs else [],
            "created_at": t.created_at,
            "started_at": t.started_at,
            "completed_at": t.completed_at,
            "depends_on": dep_map.get(t.id, []),
        }
        for t in tasks
    ]


async def get_task(db: AsyncSession, task_id: int) -> Task | None:
    result = await db.execute(select(Task).where(Task.id == task_id))
    return result.scalar_one_or_none()


async def create_task(db: AsyncSession, company_id: int, name: str, role_key: str, description: str = "", parent_task_id: int | None = None) -> Task:
    task = Task(company_id=company_id, name=name, role_key=role_key, description=description, parent_task_id=parent_task_id)
    db.add(task)
    await db.commit()
    await db.refresh(task)
    return task


async def create_tasks_with_dependencies(db: AsyncSession, company_id: int, tasks_data: list[dict]) -> list[Task]:
    """Create tasks and dependencies from decomposed task list.

    幂等操作：如果同名任务已存在，则跳过创建（复用已有记录），
    避免 UniqueViolationError。
    """
    created_tasks: dict[str, Task] = {}

    # 预查已有任务（避免逐条 SELECT）
    existing_result = await db.execute(
        select(Task).where(Task.company_id == company_id)
    )
    existing_map: dict[str, Task] = {t.name: t for t in existing_result.scalars().all()}

    for td in tasks_data:
        task_name = td["name"]

        # 已存在 → 复用，跳过创建
        if task_name in existing_map:
            created_tasks[task_name] = existing_map[task_name]
            continue

        task = Task(
            company_id=company_id,
            name=task_name,
            role_key=td["role_key"],
            description=td.get("description", ""),
            design_refs=_json.dumps(td.get("design_refs", []), ensure_ascii=False) if td.get("design_refs") else None,
        )
        db.add(task)
        created_tasks[task_name] = task

    await db.flush()

    # 收集所有已有和新创建的 task ID（用于依赖关系查重）
    all_task_ids = {t.id for t in created_tasks.values()}
    if all_task_ids:
        existing_deps_result = await db.execute(
            select(TaskDependency).where(TaskDependency.task_id.in_(all_task_ids))
        )
        existing_dep_set: set[tuple[int, int]] = {
            (d.task_id, d.depends_on) for d in existing_deps_result.scalars().all()
        }
    else:
        existing_dep_set = set()

    for td in tasks_data:
        task = created_tasks.get(td["name"])
        if not task:
            continue
        for dep_name in td.get("depends_on", []):
            dep_task = created_tasks.get(dep_name)
            if dep_task and dep_task.id != task.id:
                # 避免重复依赖
                if (task.id, dep_task.id) not in existing_dep_set:
                    dep = TaskDependency(task_id=task.id, depends_on=dep_task.id)
                    db.add(dep)
                    existing_dep_set.add((task.id, dep_task.id))

    await db.commit()
    for t in created_tasks.values():
        await db.refresh(t)

    return list(created_tasks.values())


async def update_task(db: AsyncSession, task_id: int, **kwargs) -> Task | None:
    task = await get_task(db, task_id)
    if not task:
        return None
    for key, value in kwargs.items():
        if value is not None:
            setattr(task, key, value)
    await db.commit()
    await db.refresh(task)
    return task


async def get_dependency_graph(db: AsyncSession, company_id: int) -> dict:
    result = await db.execute(select(Task).where(Task.company_id == company_id))
    tasks = result.scalars().all()

    task_ids = [t.id for t in tasks]
    dep_result = await db.execute(
        select(TaskDependency).where(TaskDependency.task_id.in_(task_ids))
    )
    deps = dep_result.scalars().all()

    nodes = [
        {"id": str(t.id), "name": t.name, "role_key": t.role_key, "status": t.status}
        for t in tasks
    ]
    edges = [
        {"source": str(d.depends_on), "target": str(d.task_id)}
        for d in deps
    ]

    return {"nodes": nodes, "edges": edges}


async def cancel_task(db: AsyncSession, task_id: int) -> Task | None:
    task = await get_task(db, task_id)
    if not task:
        return None
    if task.status in ("done", "failed", "cancelled"):
        return task
    task.status = "cancelled"
    task.completed_at = None
    await db.commit()
    await db.refresh(task)
    return task


async def reset_task(db: AsyncSession, task_id: int) -> Task | None:
    task = await get_task(db, task_id)
    if not task:
        return None
    task.status = "pending"
    task.result = None
    task.error_message = None
    task.completed_at = None
    task.started_at = None
    task.iteration_count = 0
    task.retry_count = 0
    task.feedback = None
    await db.commit()
    await db.refresh(task)
    return task


async def submit_feedback(db: AsyncSession, task_id: int, feedback: str) -> Task | None:
    task = await get_task(db, task_id)
    if not task:
        return None
    if task.status != "done":
        raise ValueError(f"只能对已完成的任务提交反馈，当前状态: {task.status}")
    task.feedback = feedback
    task.status = "revision_requested"
    task.completed_at = None
    await db.commit()
    await db.refresh(task)
    return task


async def get_ready_tasks(db: AsyncSession, company_id: int) -> list[Task]:
    result = await db.execute(select(Task).where(Task.company_id == company_id, Task.status == "pending"))
    pending_tasks = list(result.scalars().all())

    if not pending_tasks:
        return []

    pending_ids = {t.id for t in pending_tasks}

    dep_result = await db.execute(
        select(TaskDependency).where(TaskDependency.task_id.in_(pending_ids))
    )
    deps = dep_result.scalars().all()

    dep_task_ids = {d.depends_on for d in deps}
    if not dep_task_ids:
        return pending_tasks

    done_result = await db.execute(
        select(Task.status).where(Task.id.in_(dep_task_ids))
    )
    dep_statuses = {row[0]: row[1] for row in done_result.all()}

    ready = []
    for task in pending_tasks:
        task_deps = [d for d in deps if d.task_id == task.id]
        all_done = all(dep_statuses.get(d.depends_on) == "done" for d in task_deps)
        if all_done:
            ready.append(task)

    return ready


async def create_bug_task(
    db: AsyncSession,
    company_id: int,
    parent_task_name: str,
    parent_task: dict,
    findings: list,
) -> Task | None:
    """从 checker 发现的问题创建 bug_fix 子任务。

    Args:
        db: 数据库会话
        company_id: 公司 ID
        parent_task_name: 父任务名称
        parent_task: 父任务 dict（来自 decomposer）
        findings: CheckIssue 对象列表
    """
    import re

    # 查找父任务
    parent_result = await db.execute(
        select(Task).where(Task.company_id == company_id, Task.name == parent_task_name)
    )
    parent_db = parent_result.scalar_one_or_none()
    if not parent_db:
        return None

    # 防重复：已有 pending/running 的 bug_fix 任务则跳过（done/failed 的允许再创建）
    existing = await db.execute(
        select(Task).where(
            Task.company_id == company_id,
            Task.parent_task_id == parent_db.id,
            Task.task_type == "bug_fix",
            Task.status.in_(["pending", "running"]),
        )
    )
    if existing.scalar_one_or_none():
        return None

    # 计算序号：已有多少个同父的 bug_fix 任务（含 done/failed 的）
    count_result = await db.execute(
        select(func.count()).where(
            Task.company_id == company_id,
            Task.parent_task_id == parent_db.id,
            Task.task_type == "bug_fix",
        )
    )
    bug_seq = (count_result.scalar() or 0) + 1

    # 构建描述：包含 findings 列表
    findings_text = "\n".join(
        f"- [{f.severity}] ({f.category}) {f.message}" for f in findings
    )

    # 从父任务 result 提取受影响文件
    impact_files = []
    if parent_db.result:
        impact_files = re.findall(r'<<<(?:FILE|EDIT):(.+?)>>>', parent_db.result)
    impact_text = ""
    if impact_files:
        unique_files = list(set(impact_files[:8]))
        impact_text = f"\n\n可能受影响的文件: {', '.join(unique_files)}"

        # 查找引用这些文件的其他任务（变更影响分析）
        try:
            all_tasks = await db.execute(
                select(Task.name, Task.result).where(
                    Task.company_id == company_id,
                    Task.name != parent_task_name,
                    Task.status.in_(["done", "pending", "running"]),
                )
            )
            related_tasks = []
            for other_name, other_result in all_tasks:
                if other_result:
                    # 从其他任务结果中提取文件路径，与当前任务写入的文件取交集
                    other_files = set(re.findall(r'<<<(?:FILE|EDIT):(.+?)>>>', other_result))
                    if other_files & set(unique_files):
                        related_tasks.append(other_name)
            if related_tasks:
                impact_text += f"\n\n这些文件也被以下任务使用，修改时注意兼容性: {', '.join(related_tasks)}"
        except Exception:
            pass

    bug_task = Task(
        company_id=company_id,
        parent_task_id=parent_db.id,
        name=f"[Bug修复] {parent_task_name}#{parent_db.id}-{bug_seq}",
        role_key=parent_task.get("role_key", "backend_dev"),
        description=(
            f"修复以下在代码审查中发现的问题：\n\n{findings_text}\n"
            f"\n请阅读相关文件，定位问题并修复。修复后确保不引入新的问题。"
            f"{impact_text}"
        ),
        design_refs=_json.dumps(parent_task.get("design_refs", []), ensure_ascii=False) if parent_task.get("design_refs") else None,
        task_type="bug_fix",
        priority=parent_db.priority + 1,
        open_findings=[
            {"severity": f.severity, "message": f.message, "category": f.category}
            for f in findings
        ] if findings else None,
    )
    db.add(bug_task)
    await db.flush()

    # bug_fix 任务依赖父任务（父已完成，所以可以立即执行）
    dep = TaskDependency(task_id=bug_task.id, depends_on=parent_db.id)
    db.add(dep)

    return bug_task


async def create_manual_bug_task(
    db: AsyncSession,
    company_id: int,
    parent_task_id: int,
    description: str,
    severity: str = "critical",
    impact_files: list[str] | None = None,
    findings: list[str] | None = None,
) -> Task:
    """用户手动创建 Bug 修复任务。

    复用 create_bug_task 的去重逻辑，但接受用户提供的描述和发现。
    自动从父任务 execution_report 提取 impact_files（如未提供）。
    """
    import re as _re

    # 查找父任务
    parent_db = await get_task(db, parent_task_id)
    if not parent_db or parent_db.company_id != company_id:
        raise ValueError(f"父任务 {parent_task_id} 不存在或不属于公司 {company_id}")

    # 防重复：已有 pending/running 的 bug_fix 任务则拒绝
    existing = await db.execute(
        select(Task).where(
            Task.company_id == company_id,
            Task.parent_task_id == parent_db.id,
            Task.task_type == "bug_fix",
            Task.status.in_(["pending", "running"]),
        )
    )
    if existing.scalar_one_or_none():
        raise ValueError(f"父任务 '{parent_db.name}' 已有待处理的 Bug 任务")

    # 计算序号
    count_result = await db.execute(
        select(func.count()).where(
            Task.company_id == company_id,
            Task.parent_task_id == parent_db.id,
            Task.task_type == "bug_fix",
        )
    )
    bug_seq = (count_result.scalar() or 0) + 1

    # 自动提取 impact_files（如用户未提供）
    if not impact_files:
        impact_files = []
        if parent_db.execution_report and isinstance(parent_db.execution_report, dict):
            impact_files = list(set(
                parent_db.execution_report.get("files_written", [])
                + parent_db.execution_report.get("files_edited", [])
            ))[:8]
        elif parent_db.result:
            impact_files = list(set(_re.findall(r'<<<(?:FILE|EDIT):(.+?)>>>', parent_db.result)))[:8]

    # 构建 open_findings JSON
    open_findings_data = [
        {"severity": severity, "message": f, "category": "manual"}
        for f in (findings or [])
    ]
    if impact_files:
        open_findings_data.append({
            "severity": severity,
            "message": f"受影响文件: {', '.join(impact_files)}",
            "category": "impact_files",
        })

    # 构建描述
    findings_text = "\n".join(f"- {f}" for f in (findings or []))
    impact_text = f"\n\n可能受影响的文件: {', '.join(impact_files)}" if impact_files else ""

    bug_task = Task(
        company_id=company_id,
        parent_task_id=parent_db.id,
        name=f"[Bug修复] {parent_db.name}#{parent_db.id}-{bug_seq}",
        role_key=parent_db.role_key,
        description=(
            f"修复用户报告的问题：\n\n{description}\n\n"
            f"具体发现：\n{findings_text}\n"
            f"请阅读相关文件，定位问题并修复。修复后确保不引入新的问题。"
            f"{impact_text}"
        ),
        task_type="bug_fix",
        priority=parent_db.priority + 1,
        open_findings=open_findings_data or None,
    )
    db.add(bug_task)
    await db.flush()

    # bug_fix 任务依赖父任务
    dep = TaskDependency(task_id=bug_task.id, depends_on=parent_db.id)
    db.add(dep)
    await db.commit()
    await db.refresh(bug_task)

    return bug_task


async def list_bug_tasks(db: AsyncSession, company_id: int) -> list[dict]:
    """列出公司所有 Bug 任务，包含父任务名称和生命周期信息。"""
    result = await db.execute(
        select(Task).where(
            Task.company_id == company_id,
            Task.task_type == "bug_fix",
        ).order_by(Task.created_at.desc())
    )
    bug_tasks = list(result.scalars().all())
    if not bug_tasks:
        return []

    # 批量查父任务名称
    parent_ids = {t.parent_task_id for t in bug_tasks if t.parent_task_id}
    parent_names: dict[int, str] = {}
    if parent_ids:
        parent_result = await db.execute(
            select(Task.id, Task.name).where(Task.id.in_(parent_ids))
        )
        parent_names = {row[0]: row[1] for row in parent_result.all()}

    return [
        {
            "id": t.id,
            "company_id": t.company_id,
            "parent_task_id": t.parent_task_id,
            "parent_task_name": parent_names.get(t.parent_task_id),
            "name": t.name,
            "description": t.description,
            "status": t.status,
            "task_type": t.task_type,
            "severity": (
                (t.open_findings or [{}])[0].get("severity")
                if isinstance(t.open_findings, list) and t.open_findings
                else None
            ),
            "impact_files": [
                fp
                for f in (t.open_findings or [])
                if isinstance(f, dict) and f.get("category") == "impact_files"
                for fp in f.get("message", "").replace("受影响文件: ", "").split(", ")
                if fp.strip()
            ],
            "findings": [
                f.get("message", "")
                for f in (t.open_findings or [])
                if isinstance(f, dict) and f.get("category") == "manual"
            ],
            "created_at": t.created_at,
            "started_at": t.started_at,
            "completed_at": t.completed_at,
        }
        for t in bug_tasks
    ]


async def get_task_lifecycle(db: AsyncSession, task_id: int) -> dict | None:
    """获取任务生命周期详情。"""
    task = await get_task(db, task_id)
    if not task:
        return None

    # 父任务名称
    parent_name = None
    if task.parent_task_id:
        parent_result = await db.execute(
            select(Task.name).where(Task.id == task.parent_task_id)
        )
        row = parent_result.first()
        parent_name = row[0] if row else None

    # 子 Bug 任务名称
    child_result = await db.execute(
        select(Task.name).where(
            Task.parent_task_id == task.id,
            Task.task_type == "bug_fix",
        )
    )
    child_names = [row[0] for row in child_result.all()]

    # 计算耗时
    duration_ms = None
    if task.started_at and task.completed_at:
        delta = task.completed_at - task.started_at
        duration_ms = int(delta.total_seconds() * 1000)

    # 从 execution_report 提取费用
    cost_usd = None
    if task.execution_report and isinstance(task.execution_report, dict):
        cost_usd = task.execution_report.get("cost_usd")

    # 构建基础 TaskOut 字典（复用 list_tasks 的格式）
    dep_result = await db.execute(
        select(TaskDependency.depends_on).where(TaskDependency.task_id == task.id)
    )
    depends_on = [row[0] for row in dep_result.all()]

    task_dict = {
        "id": task.id,
        "company_id": task.company_id,
        "parent_task_id": task.parent_task_id,
        "assigned_agent_id": task.assigned_agent_id,
        "role_key": task.role_key,
        "name": task.name,
        "description": task.description,
        "status": task.status,
        "result": task.result,
        "error_message": task.error_message,
        "priority": task.priority,
        "iteration_count": task.iteration_count,
        "max_iterations": task.max_iterations,
        "retry_count": task.retry_count if hasattr(task, "retry_count") else 0,
        "max_retries": task.max_retries if hasattr(task, "max_retries") else 2,
        "feedback": task.feedback if hasattr(task, "feedback") else None,
        "execution_report": task.execution_report if hasattr(task, "execution_report") else None,
        "error_type": task.error_type if hasattr(task, "error_type") else None,
        "quality_score": task.quality_score if hasattr(task, "quality_score") else None,
        "task_type": task.task_type if hasattr(task, "task_type") else "business",
        "open_findings": task.open_findings if hasattr(task, "open_findings") else None,
        "created_at": task.created_at,
        "started_at": task.started_at,
        "completed_at": task.completed_at,
        "depends_on": depends_on,
    }

    return {
        "task": task_dict,
        "iterations": task.iteration_count,
        "duration_ms": duration_ms,
        "cost_usd": cost_usd,
        "parent_task_name": parent_name,
        "child_bug_tasks": child_names,
    }
