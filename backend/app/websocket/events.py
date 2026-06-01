import asyncio
from datetime import datetime, timezone
from collections import deque
from app.websocket.manager import manager

# --- 日志批量写入缓冲 ---
# 将高频的 DB 写入合并为批量操作，减少连接开销
_log_buffer: deque = deque()
_LOG_FLUSH_INTERVAL = 2.0   # 秒，缓冲区刷入间隔
_LOG_FLUSH_BATCH_SIZE = 20  # 条，缓冲区刷入阈值
_flush_task_running = False


async def _flush_log_buffer():
    """将缓冲区中的日志批量写入数据库。"""
    global _flush_task_running
    if _flush_task_running:
        return
    _flush_task_running = True
    try:
        while True:
            await asyncio.sleep(_LOG_FLUSH_INTERVAL)
            if not _log_buffer:
                continue
            # 一次性取出所有待写入日志
            batch = []
            while _log_buffer:
                batch.append(_log_buffer.popleft())
            if not batch:
                continue
            try:
                from app.database import async_session
                from app.services.log_service import create_log
                async with async_session() as db:
                    for entry in batch:
                        await create_log(
                            db,
                            company_id=entry["company_id"],
                            message=entry["message"],
                            level=entry["level"],
                            agent_id=entry.get("agent_id"),
                            task_id=entry.get("task_id"),
                        )
            except Exception:
                pass  # 日志写入失败不应阻塞主流程
    except asyncio.CancelledError:
        # 程序退出时刷空剩余日志
        if _log_buffer:
            try:
                from app.database import async_session
                from app.services.log_service import create_log
                async with async_session() as db:
                    while _log_buffer:
                        entry = _log_buffer.popleft()
                        await create_log(db, company_id=entry["company_id"], message=entry["message"],
                                          level=entry["level"], agent_id=entry.get("agent_id"),
                                          task_id=entry.get("task_id"))
            except Exception:
                pass
    finally:
        _flush_task_running = False


async def _flush_log_buffer_once():
    """一次性刷入当前缓冲区（达到批量阈值时触发）。"""
    if not _log_buffer:
        return
    batch = []
    while _log_buffer:
        batch.append(_log_buffer.popleft())
    try:
        from app.database import async_session
        from app.services.log_service import create_log
        async with async_session() as db:
            for entry in batch:
                await create_log(
                    db,
                    company_id=entry["company_id"],
                    message=entry["message"],
                    level=entry["level"],
                    agent_id=entry.get("agent_id"),
                    task_id=entry.get("task_id"),
                )
    except Exception:
        pass


# --- Agent Events ---

async def emit_agent_status(company_id: str, agent_id: str, status: str, current_task_id: str | None = None, progress: str | None = None):
    await manager.broadcast_to_company(company_id, "agent:status", {
        "agent_id": str(agent_id),
        "status": status,
        "current_task_id": str(current_task_id) if current_task_id else None,
        "progress": progress,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })


async def emit_agent_heartbeat(company_id: str, agent_id: str, status: str):
    await manager.broadcast_to_company(company_id, "agent:heartbeat", {
        "agent_id": str(agent_id),
        "status": status,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })


# --- Task Events ---

async def emit_task_created(company_id: str, task: dict):
    await manager.broadcast_to_company(company_id, "task:created", task)


async def emit_task_updated(company_id: str, task_id: str, status: str, result: str | None = None, error: str | None = None):
    await manager.broadcast_to_company(company_id, "task:updated", {
        "task_id": str(task_id),
        "status": status,
        "result": result,
        "error": error,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })


def _convert_ids_to_str(obj):
    """递归将 dict/list 中的 int ID 转为 str，防止 JS Snowflake 精度丢失。"""
    if isinstance(obj, dict):
        return {k: str(v) if isinstance(v, int) else _convert_ids_to_str(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_convert_ids_to_str(v) for v in obj]
    return obj


async def emit_bug_task_created(company_id: str, task: dict):
    """Broadcast when a bug task is manually created."""
    safe_task = _convert_ids_to_str(task)
    await manager.broadcast_to_company(company_id, "bug:created", {
        **safe_task,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })


async def emit_task_progress(company_id: str, task_id: str, agent_id: str, message: str, progress_pct: int | None = None):
    await manager.broadcast_to_company(company_id, "task:progress", {
        "task_id": str(task_id),
        "agent_id": str(agent_id),
        "message": message,
        "progress_pct": progress_pct,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })


# --- Workflow Events ---

async def emit_workflow_stage(company_id: str, stage: str, data: dict | None = None):
    await manager.broadcast_to_company(company_id, "workflow:stage", {
        "stage": stage,
        "data": data,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })


async def emit_review_required(company_id: str, review_type: str, content: str):
    await manager.broadcast_to_company(company_id, "review:required", {
        "review_type": review_type,
        "content": content,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })


async def emit_execution_completed(company_id: str, summary: dict):
    await manager.broadcast_to_company(company_id, "execution:completed", {
        "summary": summary,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })


# --- Log Events ---

async def emit_node_timing(company_id: str, node: str, duration_ms: int, iteration: int):
    await manager.broadcast_to_company(company_id, "workflow:node_timing", {
        "node": node,
        "duration_ms": duration_ms,
        "iteration": iteration,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })


async def emit_node_token_usage(company_id: str, node: str, input_tokens: int, output_tokens: int, total_tokens: int):
    await manager.broadcast_to_company(company_id, "workflow:node_token_usage", {
        "node": node,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })


async def emit_node_profile(company_id: str, node: str, spans: dict):
    """推送单个节点的 span 明细（方法级耗时）"""
    await manager.broadcast_to_company(company_id, "workflow:node_profile", {
        "node": node,
        "spans": spans,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })


async def emit_log_entry(company_id: str, agent_id: str, message: str, level: str = "info", task_id: str | None = None):
    # 1. 广播到前端（实时，不缓冲）
    await manager.broadcast_to_company(company_id, "log:entry", {
        "agent_id": str(agent_id),
        "task_id": str(task_id) if task_id else None,
        "level": level,
        "message": message,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })
    # 2. 缓冲写入数据库（批量，减少连接开销）
    _log_buffer.append({
        "company_id": int(company_id),
        "message": message,
        "level": level,
        "agent_id": int(agent_id) if agent_id and agent_id != "system" else None,
        "task_id": int(task_id) if task_id else None,
    })
    # 超过批量阈值或缓冲区积累太多时立即刷入
    if len(_log_buffer) >= _LOG_FLUSH_BATCH_SIZE:
        asyncio.ensure_future(_flush_log_buffer_once())
    elif not _flush_task_running:
        # 启动后台刷入任务（只启动一次）
        asyncio.ensure_future(_flush_log_buffer())
