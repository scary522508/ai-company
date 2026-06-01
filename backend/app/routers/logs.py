from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services import log_service

router = APIRouter(prefix="/api", tags=["logs"])


@router.get("/companies/{company_id}/logs")
async def list_company_logs(
    company_id: int,
    task_id: int | None = Query(None, description="按任务ID筛选日志"),
    limit: int = Query(200, le=500),
    db: AsyncSession = Depends(get_db),
):
    logs = await log_service.list_logs(db, company_id=company_id, task_id=task_id, limit=limit)
    return [
        {
            "id": str(log.id),
            "company_id": str(log.company_id),
            "agent_id": str(log.agent_id) if log.agent_id else None,
            "task_id": str(log.task_id) if log.task_id else None,
            "level": log.level,
            "message": log.message,
            "metadata": log.metadata_,
            "created_at": log.created_at.isoformat() if log.created_at else None,
        }
        for log in logs
    ]
