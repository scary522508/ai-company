from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.task import Task
from app.services import task_service, workflow_service
from app.schemas.task import TaskUpdate, TaskOut, TaskFeedback, BugTaskCreate, BugTaskOut, FileImpactRequest
from app.services import impact_service

router = APIRouter(prefix="/api", tags=["tasks"])


@router.get("/companies/{company_id}/tasks", response_model=list[TaskOut])
async def list_tasks(
    company_id: int,
    status: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
):
    return await task_service.list_tasks(db, company_id, status)


@router.get("/tasks/{task_id}", response_model=TaskOut)
async def get_task(task_id: int, db: AsyncSession = Depends(get_db)):
    task = await task_service.get_task(db, task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    deps = await _get_task_deps(db, task_id)
    return {**_task_to_dict(task), "depends_on": deps}


@router.put("/tasks/{task_id}", response_model=TaskOut)
async def update_task(task_id: int, data: TaskUpdate, db: AsyncSession = Depends(get_db)):
    task = await task_service.update_task(db, task_id, **data.model_dump(exclude_none=True))
    if not task:
        raise HTTPException(404, "Task not found")
    deps = await _get_task_deps(db, task_id)
    return {**_task_to_dict(task), "depends_on": deps}


@router.get("/companies/{company_id}/tasks/dependency-graph")
async def get_dependency_graph(company_id: int, db: AsyncSession = Depends(get_db)):
    return await task_service.get_dependency_graph(db, company_id)


@router.post("/tasks/{task_id}/cancel")
async def cancel_task(task_id: int, db: AsyncSession = Depends(get_db)):
    """取消单个任务"""
    task = await task_service.cancel_task(db, task_id)
    if not task:
        raise HTTPException(404, "Task not found")
    deps = await _get_task_deps(db, task_id)
    return {**_task_to_dict(task), "depends_on": deps}


@router.post("/tasks/{task_id}/reset")
async def reset_task(
    task_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """重置单个任务为待执行状态，并自动恢复工作流执行"""
    task = await task_service.reset_task(db, task_id)
    if not task:
        raise HTTPException(404, "Task not found")

    # 如果所属公司处于 failed/cancelled 状态，自动恢复执行
    from app.models.company import Company
    company_result = await db.execute(select(Company).where(Company.id == task.company_id))
    company = company_result.scalar_one_or_none()
    if company and company.status in ("failed", "cancelled"):
        await workflow_service.update_company_status(db, task.company_id, "executing")

        # 触发 workflow resume
        from app.routers.workflow import _run_workflow_resume
        background_tasks.add_task(
            _run_workflow_resume,
            str(task.company_id),
            company.requirement,
        )

    deps = await _get_task_deps(db, task_id)
    return {**_task_to_dict(task), "depends_on": deps}


@router.post("/tasks/{task_id}/feedback")
async def submit_task_feedback(task_id: int, data: TaskFeedback, db: AsyncSession = Depends(get_db)):
    """提交任务验收反馈（将 done 任务改为 revision_requested）"""
    task = await task_service.submit_feedback(db, task_id, data.feedback)
    if not task:
        raise HTTPException(404, "Task not found")
    deps = await _get_task_deps(db, task_id)
    # 通知 WebSocket
    try:
        from app.websocket.events import emit_task_updated
        await emit_task_updated(str(task.company_id), _task_to_dict(task))
    except Exception:
        pass
    return {**_task_to_dict(task), "depends_on": deps}


# --- Bug Task Endpoints ---

@router.post("/companies/{company_id}/bug-tasks", response_model=BugTaskOut)
async def create_bug_task(
    company_id: int,
    data: BugTaskCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """用户手动创建 Bug 修复任务"""
    try:
        bug_task = await task_service.create_manual_bug_task(
            db=db,
            company_id=company_id,
            parent_task_id=data.parent_task_id,
            description=data.description,
            severity=data.severity,
            impact_files=data.impact_files,
            findings=data.findings,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))

    # 如果所属公司处于 failed/cancelled 状态，恢复执行
    from app.models.company import Company
    company_result = await db.execute(select(Company).where(Company.id == company_id))
    company = company_result.scalar_one_or_none()
    if company and company.status in ("failed", "cancelled"):
        from app.services import workflow_service
        await workflow_service.update_company_status(db, company_id, "executing")
        from app.routers.workflow import _run_workflow_resume
        background_tasks.add_task(_run_workflow_resume, str(company_id), company.requirement)

    # WebSocket 通知
    try:
        from app.websocket.events import emit_bug_task_created
        await emit_bug_task_created(str(company_id), _task_to_dict(bug_task))
    except Exception:
        pass

    # 构建返回
    parent_result = await db.execute(select(Task.name).where(Task.id == data.parent_task_id))
    parent_row = parent_result.first()
    return {
        "id": bug_task.id,
        "company_id": bug_task.company_id,
        "parent_task_id": bug_task.parent_task_id,
        "parent_task_name": parent_row[0] if parent_row else None,
        "name": bug_task.name,
        "description": bug_task.description,
        "status": bug_task.status,
        "task_type": bug_task.task_type,
        "severity": data.severity,
        "impact_files": [fp for f in (bug_task.open_findings or [])
                         if isinstance(f, dict) and f.get("category") == "impact_files"
                         for fp in f.get("message", "").replace("受影响文件: ", "").split(", ")
                         if fp.strip()],
        "findings": data.findings,
        "created_at": bug_task.created_at,
        "started_at": bug_task.started_at,
        "completed_at": bug_task.completed_at,
    }


@router.get("/companies/{company_id}/bug-tasks", response_model=list[BugTaskOut])
async def list_bug_tasks(company_id: int, db: AsyncSession = Depends(get_db)):
    """列出公司所有 Bug 任务"""
    return await task_service.list_bug_tasks(db, company_id)


@router.get("/tasks/{task_id}/lifecycle")
async def get_task_lifecycle(task_id: int, db: AsyncSession = Depends(get_db)):
    """获取任务生命周期详情"""
    lifecycle = await task_service.get_task_lifecycle(db, task_id)
    if not lifecycle:
        raise HTTPException(404, "Task not found")
    return lifecycle


async def _get_task_deps(db: AsyncSession, task_id: int) -> list[int]:
    from app.models.task import TaskDependency
    from sqlalchemy import select
    result = await db.execute(select(TaskDependency.depends_on).where(TaskDependency.task_id == task_id))
    return [row[0] for row in result.all()]


# --- Impact Analysis Endpoints ---

@router.get("/companies/{company_id}/impact/file")
async def analyze_file_impact(
    company_id: int,
    path: str = Query(..., description="文件路径"),
    db: AsyncSession = Depends(get_db),
):
    """分析单个文件变更的影响"""
    return await impact_service.analyze_file_impact(db, company_id, path)


@router.post("/companies/{company_id}/impact/batch")
async def analyze_batch_impact(
    company_id: int,
    data: FileImpactRequest,
    db: AsyncSession = Depends(get_db),
):
    """批量分析文件变更影响"""
    return await impact_service.analyze_batch_impact(db, company_id, data.file_paths)


@router.get("/companies/{company_id}/impact/file-index")
async def get_file_impact_index(company_id: int, db: AsyncSession = Depends(get_db)):
    """获取完整的 文件→任务 索引"""
    index = await impact_service.build_file_impact_index(db, company_id)
    return [
        {
            "file_path": fp,
            "task_names": [e["task_name"] for e in entries],
            "task_statuses": [e["status"] for e in entries],
        }
        for fp, entries in sorted(index.items())
    ]


def _task_to_dict(task) -> dict:
    return {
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
    }
