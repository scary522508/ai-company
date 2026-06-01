import asyncio
import logging
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services import workflow_service, task_service, company_service
from app.schemas.workflow import WorkflowState, RequirementUpdate, CompanyVersionOut, AnalysisReportUpdate
from app.core.graph import WorkflowEngine

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/companies", tags=["workflow"])

# 运行中的引擎注册表
_running_engines: dict[str, WorkflowEngine] = {}


def _fire_and_forget(coro):
    """在已有事件循环中安全地发射异步任务（不阻塞、不崩溃）"""
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(coro)
    except RuntimeError:
        asyncio.ensure_future(coro)


async def _get_company_workdir(company_id: int) -> str:
    """获取公司的工作目录路径（确保返回绝对路径）"""
    from app.database import async_session
    from app.core.tools.sandbox import ensure_workspace_dir
    async with async_session() as db:
        company = await company_service.get_company(db, company_id)
        if company and company.workdir:
            return ensure_workspace_dir(company.workdir)
    return ""


async def _run_workflow(company_id: str, requirement: str):
    """后台执行工作流（从需求分析开始）"""
    print(f"[WORKFLOW] _run_workflow 启动 | company={company_id}")
    from app.websocket.events import (
        emit_workflow_stage, emit_log_entry, emit_task_updated,
        emit_execution_completed,
    )
    from app.database import async_session

    cid = int(company_id)

    # 获取公司工作目录
    workdir = await _get_company_workdir(cid)

    def on_stage_change(state):
        stage = state.get("stage", "idle")
        print(f"[WORKFLOW]   阶段: {stage}")
        _fire_and_forget(emit_workflow_stage(company_id, stage))

    def on_log(msg):
        print(f"[WORKFLOW]   {msg}")
        _fire_and_forget(emit_log_entry(company_id, "system", msg, "info"))

    engine = WorkflowEngine(on_stage_change=on_stage_change, on_log=on_log)
    _running_engines[company_id] = engine

    result = None
    try:
        result = await engine.run(company_id, requirement, workdir=workdir)

        # 将结果写入数据库
        async with async_session() as db:
            await workflow_service.update_company_analysis(
                db, cid,
                analysis_report=result.get("analysis_report", ""),
                product_doc=result.get("product_doc", ""),
            )

            # Always persist the final stage
            final_stage = result.get("stage", "idle")
            if final_stage in ("decomposed", "completed", "awaiting_review", "approved", "failed", "cancelled"):
                await workflow_service.update_company_status(db, cid, final_stage)

            # 如果有任务拆解结果，写入数据库
            if result.get("tasks"):
                tasks_data = result["tasks"]
                await task_service.create_tasks_with_dependencies(db, cid, tasks_data)
                print(f"[WORKFLOW]   任务拆解结果已保存 ({len(tasks_data)} 个任务)")
                _fire_and_forget(emit_workflow_stage(company_id, "decomposed"))

            # 持久化节点耗时统计
            timing = result.get("_timing")
            if timing and hasattr(timing, "summary"):
                await workflow_service.update_company_timing(db, cid, timing.summary())

            # 持久化 Token 消耗统计
            token_tracker = result.get("_token_tracker")
            if token_tracker and hasattr(token_tracker, "summary"):
                await workflow_service.update_company_token_stats(db, cid, token_tracker.summary())

            # 持久化代码级性能剖析统计
            profiler = result.get("_profiler")
            if profiler and hasattr(profiler, "summary"):
                await workflow_service.update_company_profile_stats(db, cid, profiler.summary())

    except Exception as e:
        print(f"[WORKFLOW]   分析异常: {e}")
        import traceback
        traceback.print_exc()
        logger.error(f"Workflow error: {e}")
        async with async_session() as db:
            await workflow_service.update_company_status(db, cid, "failed")
        _fire_and_forget(emit_log_entry(company_id, "system", f"工作流执行失败: {e}", "error"))
    finally:
        _running_engines.pop(company_id, None)
        stage = result.get("stage", "?") if result else "error"
        print(f"[WORKFLOW] _run_workflow 结束 | 阶段: {stage}")


async def _run_workflow_approved(company_id: str, requirement: str):
    """审核通过后执行：先拆解任务存入DB，再从DB加载执行"""
    import os as _os
    print(f"[WORKFLOW] _run_workflow_approved 启动 | company={company_id}")
    from app.websocket.events import (
        emit_workflow_stage, emit_log_entry, emit_task_updated,
        emit_execution_completed,
    )
    from app.database import async_session

    cid = int(company_id)

    # 加载公司数据
    async with async_session() as db:
        company = await workflow_service.get_company(db, cid)
        if not company:
            print(f"[WORKFLOW]   公司 {cid} 不存在，退出")
            return

    analysis_report = company.analysis_report or ""
    product_doc = company.product_doc or ""
    workdir = await _get_company_workdir(cid)

    # 如果缺少 PRD，先跑 planner（resume 时可能跳过了 planner 阶段）
    if not product_doc or len(product_doc) < 200:
        print(f"[WORKFLOW]   product_doc 为空或过短 ({len(product_doc)} 字符)，先跑 planner")
        from app.core.nodes.planner import planner_node
        from app.core.state import create_initial_state

        planner_state = create_initial_state(company_id, requirement, workdir)
        try:
            planner_state = await planner_node(planner_state)
            product_doc = planner_state.get("product_doc", "")
            analysis_report = planner_state.get("analysis_report", "")

            if product_doc:
                async with async_session() as db:
                    await workflow_service.update_company_analysis(db, cid, analysis_report=analysis_report, product_doc=product_doc)
                print(f"[WORKFLOW]   planner 完成，PRD 长度: {len(product_doc)} 字符")
        except Exception as e:
            print(f"[WORKFLOW]   planner 失败: {e}，使用原始 requirement 继续")

    def on_stage_change(state):
        stage = state.get("stage", "idle")
        print(f"[WORKFLOW]   阶段变更: {stage}")
        _fire_and_forget(emit_workflow_stage(company_id, stage))

    def on_log(msg):
        print(f"[WORKFLOW]   {msg}")
        _fire_and_forget(emit_log_entry(company_id, "system", msg, "info"))

    # ===== 阶段1: 拆解任务并保存到 DB =====
    print(f"[WORKFLOW] === 阶段1: 任务拆解 ===")
    from app.core.nodes.decomposer import decomposer_node
    from app.core.state import create_initial_state
    import time as _time

    decompose_state = create_initial_state(company_id, requirement, workdir)
    decompose_state["stage"] = "approved"
    decompose_state["review_approved"] = True
    decompose_state["analysis_report"] = analysis_report
    decompose_state["product_doc"] = product_doc

    try:
        async with async_session() as db:
            decompose_state["_db"] = db
            decompose_timing = decompose_state["_timing"]
            decompose_timing.start_node("decomposer", 0)
            decompose_state = await decomposer_node(decompose_state)
            duration = decompose_timing.end_node("decomposer", 0)
            if duration is not None:
                print(f"[WORKFLOW]   任务拆解完成，耗时 {duration/1000:.1f}s")

            # 持久化阶段1的 timing + token + profiler（避免丢失）
            decompose_token = decompose_state.get("_token_tracker")
            decompose_profiler = decompose_state.get("_profiler")
            if decompose_timing and hasattr(decompose_timing, "summary"):
                await workflow_service.update_company_timing(db, cid, decompose_timing.summary())
            if decompose_token and hasattr(decompose_token, "summary"):
                await workflow_service.update_company_token_stats(db, cid, decompose_token.summary())
            if decompose_profiler and hasattr(decompose_profiler, "summary"):
                await workflow_service.update_company_profile_stats(db, cid, decompose_profiler.summary())

            decompose_state.pop("_db", None)
    except Exception as e:
        import traceback
        print(f"[WORKFLOW]   阶段1 任务拆解异常: {e}")
        traceback.print_exc()
        async with async_session() as db:
            await workflow_service.update_company_status(db, cid, "failed")
        _fire_and_forget(emit_log_entry(company_id, "system", f"任务拆解失败: {e}", "error"))
        return

    tasks_data = decompose_state.get("tasks", [])
    print(f"[WORKFLOW]   拆解完成，共 {len(tasks_data)} 个任务: {[t['name'] for t in tasks_data]}")

    if not tasks_data:
        print("[WORKFLOW]   无任务，退出")
        async with async_session() as db:
            await workflow_service.update_company_status(db, cid, "failed")
        return

    # 保存任务到 DB（executor 才能查到并更新状态）
    async with async_session() as db:
        await task_service.create_tasks_with_dependencies(db, cid, tasks_data)
        print(f"[WORKFLOW]   任务已保存到 DB")

    # 注意：不单独发射 "decomposed" 阶段，直接进入执行阶段
    # 这样前端不会短暂显示 "确认自动化开发" 按钮

    # ===== 阶段2: 从 DB 加载任务并执行 =====
    print(f"[WORKFLOW] === 阶段2: 执行任务 ===")
    engine = WorkflowEngine(on_stage_change=on_stage_change, on_log=on_log)
    _running_engines[company_id] = engine

    try:
        result = await engine.run_resume_from_failed(
            company_id, requirement, workdir=workdir
        )

        async with async_session() as db:
            final_stage = result.get("stage", "idle")
            if final_stage in ("decomposed", "completed", "awaiting_review", "approved", "failed", "cancelled"):
                await workflow_service.update_company_status(db, cid, final_stage)

            if result.get("stage") == "completed":
                results = result.get("results", {})
                print(f"[WORKFLOW]   执行完成，成功 {len(results)}/{len(tasks_data)} 个任务")
                await workflow_service.update_company_status(db, cid, "completed")
                _fire_and_forget(emit_execution_completed(
                    company_id,
                    {"total_tasks": len(tasks_data), "completed": len(results)},
                ))
            else:
                print(f"[WORKFLOW]   执行结束，最终阶段: {final_stage}")

            # 持久化节点耗时统计
            timing = result.get("_timing")
            if timing and hasattr(timing, "summary"):
                await workflow_service.update_company_timing(db, cid, timing.summary())

            # 持久化 Token 消耗统计
            token_tracker = result.get("_token_tracker")
            if token_tracker and hasattr(token_tracker, "summary"):
                await workflow_service.update_company_token_stats(db, cid, token_tracker.summary())

            # 持久化代码级性能剖析统计
            profiler = result.get("_profiler")
            if profiler and hasattr(profiler, "summary"):
                await workflow_service.update_company_profile_stats(db, cid, profiler.summary())

    except Exception as e:
        print(f"[WORKFLOW]   执行异常: {e}")
        import traceback
        traceback.print_exc()
        logger.error(f"Workflow error: {e}")
        async with async_session() as db:
            await workflow_service.update_company_status(db, cid, "failed")
        _fire_and_forget(emit_log_entry(company_id, "system", f"工作流执行失败: {e}", "error"))
    finally:
        _running_engines.pop(company_id, None)
        print(f"[WORKFLOW] _run_workflow_approved 结束")


async def _run_workflow_resume(company_id: str, requirement: str):
    """从失败/取消状态恢复执行：跳过拆解，直接从 executing 开始"""
    from app.websocket.events import (
        emit_workflow_stage, emit_log_entry, emit_task_updated,
        emit_execution_completed,
    )
    from app.database import async_session

    cid = int(company_id)

    # Load existing company data
    async with async_session() as db:
        company = await workflow_service.get_company(db, cid)
        if not company:
            return

    workdir = await _get_company_workdir(cid)

    def on_stage_change(state):
        stage = state.get("stage", "idle")
        _fire_and_forget(emit_workflow_stage(company_id, stage))

    def on_log(msg):
        _fire_and_forget(emit_log_entry(company_id, "system", msg, "info"))

    engine = WorkflowEngine(on_stage_change=on_stage_change, on_log=on_log)
    _running_engines[company_id] = engine

    try:
        result = await engine.run_resume_from_failed(
            company_id, requirement, workdir=workdir
        )

        async with async_session() as db:
            final_stage = result.get("stage", "idle")
            if final_stage in ("decomposed", "completed", "awaiting_review", "approved", "failed", "cancelled"):
                await workflow_service.update_company_status(db, cid, final_stage)

            if result.get("stage") == "completed":
                _fire_and_forget(emit_execution_completed(
                    company_id,
                    {"total_tasks": len(result.get("tasks", [])), "completed": len(result.get("results", {}))}
                ))

            # 持久化节点耗时统计
            timing = result.get("_timing")
            if timing and hasattr(timing, "summary"):
                await workflow_service.update_company_timing(db, cid, timing.summary())

            # 持久化 Token 消耗统计
            token_tracker = result.get("_token_tracker")
            if token_tracker and hasattr(token_tracker, "summary"):
                await workflow_service.update_company_token_stats(db, cid, token_tracker.summary())

            # 持久化代码级性能剖析统计
            profiler = result.get("_profiler")
            if profiler and hasattr(profiler, "summary"):
                await workflow_service.update_company_profile_stats(db, cid, profiler.summary())

    except Exception as e:
        logger.error(f"Workflow resume error: {e}")
        async with async_session() as db:
            await workflow_service.update_company_status(db, cid, "failed")
        _fire_and_forget(emit_log_entry(company_id, "system", f"工作流恢复执行失败: {e}", "error"))
    finally:
        _running_engines.pop(company_id, None)


async def _run_conflict_analysis(
    company_id: str,
    old_requirement: str,
    new_requirement: str,
):
    """后台执行冲突分析"""
    from app.core.nodes.conflict_analyzer import analyze_conflicts
    from app.websocket.events import emit_log_entry, emit_workflow_stage
    from app.database import async_session
    from sqlalchemy import select, update
    from app.models.task import Task

    cid = int(company_id)

    _fire_and_forget(emit_log_entry(company_id, "system", "正在进行需求冲突分析...", "info"))

    async with async_session() as db:
        # 获取所有任务
        result = await db.execute(select(Task).where(Task.company_id == cid))
        tasks = [
            {"name": t.name, "role_key": t.role_key, "status": t.status, "description": t.description}
            for t in result.scalars().all()
        ]

        workdir = await _get_company_workdir(cid)

        # 执行冲突分析
        analysis = await analyze_conflicts(old_requirement, new_requirement, tasks, db, workdir)

        if analysis["has_conflicts"]:
            _fire_and_forget(emit_log_entry(
                company_id, "system",
                f"检测到 {len(analysis['conflicts'])} 个冲突任务: {analysis['summary']}",
                "warn",
            ))

            # 停止冲突任务的执行，标记为 superseded
            for conflict in analysis["conflicts"]:
                task_name = conflict.get("task_name", "")
                if task_name:
                    await db.execute(
                        update(Task)
                        .where(Task.company_id == cid, Task.name == task_name, Task.status == "running")
                        .values(status="superseded", completed_at=None)
                    )
            await db.commit()

            # 设为 conflict_review 状态
            await workflow_service.update_company_status(db, cid, "conflict_review")
            _fire_and_forget(emit_workflow_stage(company_id, "conflict_review"))

            # 创建新任务（如果有）
            new_tasks = analysis.get("new_tasks", [])
            if new_tasks:
                await task_service.create_tasks_with_dependencies(db, cid, new_tasks)
                _fire_and_forget(emit_log_entry(
                    company_id, "system",
                    f"已创建 {len(new_tasks)} 个新任务",
                    "info",
                ))
        else:
            _fire_and_forget(emit_log_entry(
                company_id, "system",
                f"冲突分析完成: {analysis['summary']}",
                "info",
            ))


# --- Workflow endpoints ---

@router.post("/{company_id}/analysis/start")
async def start_analysis(
    company_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """启动 AI 分析（后台执行）"""
    company = await workflow_service.get_company(db, company_id)
    if not company:
        raise HTTPException(404, "Company not found")

    await workflow_service.update_company_status(db, company_id, "analyzing")

    background_tasks.add_task(
        _run_workflow,
        str(company_id),
        company.requirement,
    )
    return {"ok": True, "message": "Analysis started"}


@router.get("/{company_id}/workflow", response_model=WorkflowState)
async def get_workflow_state(company_id: int, db: AsyncSession = Depends(get_db)):
    company = await workflow_service.get_company(db, company_id)
    if not company:
        raise HTTPException(404, "Company not found")
    latest_review = await workflow_service.get_latest_review(db, company_id)

    # 获取失败任务的错误信息
    errors = {}
    failure_reason = None
    if company.status == "failed":
        from sqlalchemy import select
        from app.models.task import Task
        result = await db.execute(
            select(Task).where(Task.company_id == company_id, Task.status == "failed")
        )
        for t in result.scalars().all():
            if t.error_message:
                errors[t.name] = t.error_message
        if errors:
            parts = [f"{name}: {msg}" for name, msg in errors.items()]
            failure_reason = "；".join(parts)

    return WorkflowState(
        company_id=company.id,
        stage=company.status,
        analysis_report=company.analysis_report,
        product_doc=company.product_doc,
        review_approved=latest_review.status == "approved" if latest_review else False,
        errors=errors,
        failure_reason=failure_reason,
        timing_stats=company.timing_stats,
        token_stats=company.token_stats,
        profile_stats=company.profile_stats,
        role_requirements=company.role_requirements,
    )


@router.put("/{company_id}/analysis-report")
async def update_analysis_report(
    company_id: int,
    data: AnalysisReportUpdate,
    db: AsyncSession = Depends(get_db),
):
    """修改分析报告（审核前可编辑）"""
    company = await workflow_service.get_company(db, company_id)
    if not company:
        raise HTTPException(404, "Company not found")
    if company.status not in ("awaiting_review", "idle", "draft", "analyzing"):
        raise HTTPException(400, f"当前状态 {company.status} 不允许修改分析报告")
    await workflow_service.update_company_analysis(db, company_id, data.analysis_report)
    return {"ok": True}


@router.post("/{company_id}/workflow/approve")
async def approve_review(
    company_id: int,
    db: AsyncSession = Depends(get_db),
):
    """审核通过 → 等待用户确认开始自动化开发"""
    company = await workflow_service.get_company(db, company_id)
    if not company:
        raise HTTPException(404, "Company not found")

    await workflow_service.submit_review(db, company_id, "analysis_report", approved=True)
    await workflow_service.update_company_status(db, company_id, "approved")
    return {"ok": True, "stage": "approved"}


@router.post("/{company_id}/workflow/reject")
async def reject_review(company_id: int, db: AsyncSession = Depends(get_db)):
    company = await workflow_service.get_company(db, company_id)
    if not company:
        raise HTTPException(404, "Company not found")
    await workflow_service.submit_review(db, company_id, "analysis_report", approved=False)
    await workflow_service.update_company_status(db, company_id, "idle")
    return {"ok": True, "stage": "idle"}


@router.post("/{company_id}/workflow/start-execution")
async def start_execution(
    company_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """启动自动化执行"""
    company = await workflow_service.get_company(db, company_id)
    if not company:
        raise HTTPException(404, "Company not found")
    if company.status not in ("approved", "decomposed"):
        raise HTTPException(400, f"当前状态 {company.status} 不允许启动执行")

    # 检查 DB 是否已有任务，而不是依赖 status 判断
    from sqlalchemy import select, func
    from app.models.task import Task
    task_count_result = await db.execute(
        select(func.count()).select_from(Task).where(Task.company_id == company_id)
    )
    task_count = task_count_result.scalar() or 0

    await workflow_service.update_company_status(db, company_id, "executing")

    if task_count == 0:
        # 没有任务：先拆解再执行
        print(f"[WORKFLOW] start_execution: 无任务 ({company.status})，走拆解+执行")
        background_tasks.add_task(
            _run_workflow_approved,
            str(company_id),
            company.requirement,
        )
    else:
        # 有任务：直接从执行阶段恢复
        print(f"[WORKFLOW] start_execution: 已有 {task_count} 个任务，走恢复执行")
        background_tasks.add_task(
            _run_workflow_resume,
            str(company_id),
            company.requirement,
        )
    return {"ok": True, "message": "Execution started"}


@router.post("/{company_id}/workflow/cancel")
async def cancel_workflow(company_id: int, db: AsyncSession = Depends(get_db)):
    """取消正在执行的工作流"""
    company = await workflow_service.get_company(db, company_id)
    if not company:
        raise HTTPException(404, "Company not found")

    engine = _running_engines.get(str(company_id))
    if engine:
        engine.cancel()

    # 1. 将所有 running 任务重置为 pending（而不是 cancelled，恢复时可以重新执行）
    #    error_message 留作恢复提示，告诉 LLM 此任务之前已部分执行
    from sqlalchemy import update
    from app.models.task import Task
    resume_hint = "[已中断] 此任务之前已被中断，项目中可能已存在相关文件。请先用 file_list 查看目录，读取已有文件确认状态，只补充或修正缺失的部分，不要重写已正确的文件。"
    await db.execute(
        update(Task)
        .where(Task.company_id == company_id, Task.status == "running")
        .values(status="pending", assigned_agent_id=None,
                retry_count=0, error_message=resume_hint, started_at=None, completed_at=None)
    )

    # 2. 释放该公司所有 busy 状态的 Agent
    from app.models.company import Agent as AgentModel, CompanyRole as CompanyRoleModel
    from sqlalchemy import select
    company_role_ids = await db.execute(
        select(CompanyRoleModel.id).where(CompanyRoleModel.company_id == company_id)
    )
    cr_ids = [row[0] for row in company_role_ids.all()]
    if cr_ids:
        await db.execute(
            update(AgentModel)
            .where(AgentModel.company_role_id.in_(cr_ids), AgentModel.status == "busy")
            .values(status="idle", current_task_id=None)
        )

    await db.commit()
    await workflow_service.update_company_status(db, company_id, "cancelled")
    return {"ok": True, "stage": "cancelled"}


@router.post("/{company_id}/workflow/resume")
async def resume_workflow(
    company_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """从失败状态恢复执行：重置所有 failed 任务为 pending，重新启动引擎"""
    company = await workflow_service.get_company(db, company_id)
    if not company:
        raise HTTPException(404, "Company not found")
    if company.status not in ("failed", "cancelled"):
        raise HTTPException(400, f"当前状态 {company.status} 不允许恢复执行")

    # 重置所有 failed/running 任务为 pending，清空 agent 分配
    # failed 任务保留 error_message（让 LLM 知道上次失败原因），running 任务加中断提示
    from sqlalchemy import select, update
    from app.models.task import Task
    # running → pending（中断恢复）
    resume_hint = "[已中断] 此任务之前已被中断，项目中可能已存在相关文件。请先用 file_list 查看目录，读取已有文件确认状态，只补充或修正缺失的部分，不要重写已正确的文件。"
    await db.execute(
        update(Task)
        .where(Task.company_id == company_id, Task.status == "running")
        .values(status="pending", retry_count=0, error_message=resume_hint, started_at=None, completed_at=None, assigned_agent_id=None)
    )
    # failed → pending（失败重试，保留原始 error_message 供 LLM 参考）
    await db.execute(
        update(Task)
        .where(Task.company_id == company_id, Task.status == "failed")
        .values(status="pending", retry_count=0, started_at=None, completed_at=None, assigned_agent_id=None)
    )
    await db.commit()

    # 检查是否真的有任务（中断可能发生在拆解阶段，此时 DB 中无任务）
    from sqlalchemy import func
    task_count_result = await db.execute(
        select(func.count()).select_from(Task).where(Task.company_id == company_id)
    )
    task_count = task_count_result.scalar() or 0

    if task_count == 0:
        # 没有任务（中断发生在拆解前），走拆解+执行流程
        print(f"[WORKFLOW] resume: 无任务，走拆解+执行")
        await workflow_service.update_company_status(db, company_id, "decomposing")
        background_tasks.add_task(
            _run_workflow_approved,
            str(company_id),
            company.requirement,
        )
        return {"ok": True, "stage": "decomposing", "message": "任务未拆解，重新开始拆解+执行"}

    await workflow_service.update_company_status(db, company_id, "executing")

    background_tasks.add_task(
        _run_workflow_resume,
        str(company_id),
        company.requirement,
    )
    return {"ok": True, "stage": "executing", "message": "工作流已恢复执行"}


@router.put("/{company_id}/requirement")
async def update_requirement(
    company_id: int,
    data: RequirementUpdate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """更新/补充项目需求（自动创建版本快照，异步进行冲突分析）"""
    company = await workflow_service.get_company(db, company_id)
    if not company:
        raise HTTPException(404, "Company not found")

    old_requirement = company.requirement

    version_info = await workflow_service.update_requirement(
        db, company_id,
        new_requirement=data.requirement,
        change_summary=data.change_summary,
        mode=data.mode,
    )

    # 如果有任务（已经拆解过），异步进行冲突分析
    if company.status in ("executing", "decomposed", "approved", "completed", "failed", "cancelled"):
        background_tasks.add_task(
            _run_conflict_analysis,
            str(company_id),
            old_requirement,
            data.requirement,
        )

    return version_info


@router.get("/{company_id}/versions", response_model=list[CompanyVersionOut])
async def list_company_versions(company_id: int, db: AsyncSession = Depends(get_db)):
    """获取需求版本历史"""
    return await workflow_service.list_company_versions(db, company_id)


@router.post("/{company_id}/workflow/resolve-conflicts")
async def resolve_conflicts(
    company_id: int,
    db: AsyncSession = Depends(get_db),
):
    """确认冲突方案，继续执行"""
    company = await workflow_service.get_company(db, company_id)
    if not company:
        raise HTTPException(404, "Company not found")
    if company.status != "conflict_review":
        raise HTTPException(400, f"当前状态 {company.status} 不需要冲突处理")

    await workflow_service.update_company_status(db, company_id, "executing")

    background_tasks.add_task(
        _run_workflow_approved,
        str(company_id),
        company.requirement,
    )
    return {"ok": True, "stage": "executing", "message": "冲突已处理，继续执行"}
