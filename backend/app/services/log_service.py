from sqlalchemy import select, desc
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.log import AgentLog


async def list_logs(
    db: AsyncSession,
    company_id: int,
    agent_id: int | None = None,
    task_id: int | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[AgentLog]:
    query = select(AgentLog).where(AgentLog.company_id == company_id).order_by(AgentLog.created_at)
    if agent_id:
        query = query.where(AgentLog.agent_id == agent_id)
    if task_id:
        query = query.where(AgentLog.task_id == task_id)
    query = query.limit(limit).offset(offset)
    result = await db.execute(query)
    return list(result.scalars().all())


async def create_log(
    db: AsyncSession,
    company_id: int,
    message: str,
    level: str = "info",
    agent_id: int | None = None,
    task_id: int | None = None,
    metadata: dict | None = None,
) -> AgentLog:
    log = AgentLog(
        company_id=company_id,
        message=message,
        level=level,
        agent_id=agent_id,
        task_id=task_id,
        metadata_=metadata or {},
    )
    db.add(log)
    await db.commit()
    await db.refresh(log)
    return log
