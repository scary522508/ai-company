from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services import company_service
from app.schemas.company import AgentOut

router = APIRouter(prefix="/api/companies", tags=["agents"])


@router.get("/{company_id}/agents", response_model=list[AgentOut])
async def list_company_agents(company_id: int, db: AsyncSession = Depends(get_db)):
    agents = await company_service.list_company_agents(db, company_id)
    return agents


@router.get("/{company_id}/agents/{agent_id}", response_model=AgentOut)
async def get_agent(company_id: int, agent_id: int, db: AsyncSession = Depends(get_db)):
    agents = await company_service.list_company_agents(db, company_id)
    agent = next((a for a in agents if a["id"] == agent_id), None)
    if not agent:
        raise HTTPException(404, "Agent not found")
    return agent
