from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services import company_service
from app.schemas.company import RoleCreate, RoleUpdate, RoleOut, CompanyRoleCreate, CompanyRoleUpdate, CompanyRoleOut

router = APIRouter(prefix="/api", tags=["roles"])


@router.post("/roles/sync-from-files")
async def sync_roles_from_files(force: bool = False, db: AsyncSession = Depends(get_db)):
    """从 .md 文件同步角色定义到数据库。

    force=False: 仅新增（默认，不覆盖已有）
    force=True:  强制同步，覆盖 system_prompt/display_name/tools/is_preset
    """
    from app.services.role_loader import sync_roles_from_files
    synced = await sync_roles_from_files(db, force=force)
    return {"synced": synced, "force": force}


# --- Global Roles ---

@router.get("/roles", response_model=list[RoleOut])
async def list_roles(db: AsyncSession = Depends(get_db)):
    return await company_service.list_roles(db)


@router.post("/roles", response_model=RoleOut)
async def create_role(data: RoleCreate, db: AsyncSession = Depends(get_db)):
    return await company_service.create_role(db, **data.model_dump())


@router.put("/roles/{role_id}", response_model=RoleOut)
async def update_role(role_id: int, data: RoleUpdate, db: AsyncSession = Depends(get_db)):
    role = await company_service.update_role(db, role_id, **data.model_dump(exclude_none=True))
    if not role:
        raise HTTPException(404, "Role not found")
    return role


@router.delete("/roles/{role_id}")
async def delete_role(role_id: int, db: AsyncSession = Depends(get_db)):
    role = await company_service.get_role(db, role_id)
    if not role:
        raise HTTPException(404, "Role not found")
    if role.is_preset:
        raise HTTPException(403, "系统预设角色不允许删除")
    deleted = await company_service.delete_role(db, role_id)
    if not deleted:
        raise HTTPException(404, "Role not found")
    return {"ok": True}


# --- Company Roles ---

@router.get("/companies/{company_id}/roles", response_model=list[CompanyRoleOut])
async def list_company_roles(company_id: int, db: AsyncSession = Depends(get_db)):
    rows = await company_service.list_company_roles(db, company_id)
    return rows


@router.post("/companies/{company_id}/roles", response_model=CompanyRoleOut)
async def add_company_role(company_id: int, data: CompanyRoleCreate, db: AsyncSession = Depends(get_db)):
    company = await company_service.get_company(db, company_id)
    if not company:
        raise HTTPException(404, "Company not found")
    cr = await company_service.add_company_role(db, company_id, data.role_id, data.instance_count)
    if not cr:
        raise HTTPException(400, "Failed to add role")
    # Sync agent instances
    await company_service.sync_agent_instances(db, cr["id"], cr["instance_count"])
    return cr


@router.put("/companies/{company_id}/roles/{company_role_id}", response_model=CompanyRoleOut)
async def update_company_role(company_id: int, company_role_id: int, data: CompanyRoleUpdate, db: AsyncSession = Depends(get_db)):
    cr = await company_service.update_company_role(db, company_role_id, data.instance_count)
    if not cr:
        raise HTTPException(404, "Company role not found")
    # Sync agent instances
    try:
        await company_service.sync_agent_instances(db, cr["id"], cr["instance_count"])
    except ValueError as e:
        raise HTTPException(409, str(e))
    return cr


@router.delete("/companies/{company_id}/roles/{company_role_id}")
async def remove_company_role(company_id: int, company_role_id: int, db: AsyncSession = Depends(get_db)):
    from sqlalchemy import select
    from app.models.company import CompanyRole, Role
    cr = await db.execute(
        select(CompanyRole, Role).join(Role, CompanyRole.role_id == Role.id)
        .where(CompanyRole.id == company_role_id)
    )
    row = cr.one_or_none()
    if row:
        _, role = row
        if role.role_key in ("product_manager", "architect"):
            raise HTTPException(403, f"系统必需角色 {role.display_name} 不允许移除")
    deleted = await company_service.remove_company_role(db, company_role_id)
    if not deleted:
        raise HTTPException(404, "Company role not found")
    return {"ok": True}
