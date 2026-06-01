from datetime import datetime
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.company import Company, CompanyRole, Role, Agent
from app.core.tools.sandbox import get_default_workspace_root, ensure_workspace_dir


async def list_companies(db: AsyncSession) -> list[Company]:
    result = await db.execute(select(Company).order_by(Company.created_at.desc()))
    return list(result.scalars().all())


async def get_company(db: AsyncSession, company_id: int) -> Company | None:
    result = await db.execute(select(Company).where(Company.id == company_id))
    return result.scalar_one_or_none()


async def create_company(db: AsyncSession, name: str, description: str = "", workdir: str = "", requirement: str = "") -> Company:
    # 如果未指定 workdir，默认使用 {workspace_root}/{company_name}
    if not workdir:
        workdir = name
    # 确保目录存在并获取绝对路径
    abs_workdir = ensure_workspace_dir(workdir)
    company = Company(
        name=name, description=description, workdir=abs_workdir, requirement=requirement,
        created_at=datetime.now(), updated_at=datetime.now(),
    )
    db.add(company)
    await db.commit()
    await db.refresh(company)

    # 自动初始化必需角色（PM + 架构师是工作流引擎硬编码依赖的）
    _required_role_keys = ["product_manager", "architect"]
    for role_key in _required_role_keys:
        role_result = await db.execute(select(Role).where(Role.role_key == role_key))
        role = role_result.scalar_one_or_none()
        if not role:
            # 预设角色尚未同步，跳过
            continue
        # 检查是否已关联
        existing = await db.execute(
            select(CompanyRole).where(CompanyRole.company_id == company.id, CompanyRole.role_id == role.id)
        )
        if not existing.scalar_one_or_none():
            cr = CompanyRole(company_id=company.id, role_id=role.id, instance_count=1)
            db.add(cr)
    await db.commit()

    return company


async def update_company(db: AsyncSession, company_id: int, **kwargs) -> Company | None:
    company = await get_company(db, company_id)
    if not company:
        return None
    for key, value in kwargs.items():
        if value is not None:
            if key == "workdir" and value:
                value = ensure_workspace_dir(value)
            setattr(company, key, value)
    await db.commit()
    await db.refresh(company)
    return company


async def delete_company(db: AsyncSession, company_id: int) -> bool:
    company = await get_company(db, company_id)
    if not company:
        return False

    # 先删除子任务（parent_task_id 引用），避免自引用外键冲突
    from sqlalchemy import delete as sa_delete
    from app.models.task import Task
    await db.execute(
        sa_delete(Task).where(
            Task.company_id == company_id,
            Task.parent_task_id.isnot(None),
        )
    )
    await db.delete(company)
    await db.commit()
    return True


# --- Roles (Global) ---

async def list_roles(db: AsyncSession) -> list[Role]:
    result = await db.execute(select(Role).order_by(Role.created_at))
    return list(result.scalars().all())


async def get_role(db: AsyncSession, role_id: int) -> Role | None:
    result = await db.execute(select(Role).where(Role.id == role_id))
    return result.scalar_one_or_none()


async def create_role(db: AsyncSession, **kwargs) -> Role:
    role = Role(**kwargs)
    db.add(role)
    await db.commit()
    await db.refresh(role)
    return role


async def update_role(db: AsyncSession, role_id: int, **kwargs) -> Role | None:
    role = await get_role(db, role_id)
    if not role:
        return None
    for key, value in kwargs.items():
        if value is not None:
            setattr(role, key, value)
    await db.commit()
    await db.refresh(role)
    return role


async def delete_role(db: AsyncSession, role_id: int) -> bool:
    role = await get_role(db, role_id)
    if not role:
        return False
    await db.delete(role)
    await db.commit()
    return True


# --- Company Roles ---

async def list_company_roles(db: AsyncSession, company_id: int) -> list[dict]:
    result = await db.execute(
        select(CompanyRole, Role)
        .join(Role, CompanyRole.role_id == Role.id)
        .where(CompanyRole.company_id == company_id)
    )
    rows = result.all()
    return [
        {
            "id": cr.id,
            "company_id": cr.company_id,
            "role_id": cr.role_id,
            "instance_count": cr.instance_count,
            "created_at": cr.created_at,
            "role": role,
        }
        for cr, role in rows
    ]


async def add_company_role(db: AsyncSession, company_id: int, role_id: int, instance_count: int = 1) -> dict | None:
    # Check if already exists
    result = await db.execute(
        select(CompanyRole).where(CompanyRole.company_id == company_id, CompanyRole.role_id == role_id)
    )
    existing = result.scalar_one_or_none()
    if existing:
        # Load role data
        role_result = await db.execute(select(Role).where(Role.id == existing.role_id))
        role = role_result.scalar_one_or_none()
        return {
            "id": existing.id, "company_id": existing.company_id, "role_id": existing.role_id,
            "instance_count": existing.instance_count, "created_at": existing.created_at, "role": role,
        }

    cr = CompanyRole(company_id=company_id, role_id=role_id, instance_count=instance_count)
    db.add(cr)
    await db.commit()
    await db.refresh(cr)
    # Load role data
    role_result = await db.execute(select(Role).where(Role.id == cr.role_id))
    role = role_result.scalar_one_or_none()
    return {
        "id": cr.id, "company_id": cr.company_id, "role_id": cr.role_id,
        "instance_count": cr.instance_count, "created_at": cr.created_at, "role": role,
    }


async def update_company_role(db: AsyncSession, company_role_id: int, instance_count: int) -> dict | None:
    result = await db.execute(select(CompanyRole).where(CompanyRole.id == company_role_id))
    cr = result.scalar_one_or_none()
    if not cr:
        return None

    new_count = max(0, instance_count)

    # 获取当前 agent 实例
    from app.models.company import Agent as AgentModel
    agent_result = await db.execute(
        select(AgentModel).where(AgentModel.company_role_id == company_role_id)
        .order_by(AgentModel.instance_index.asc())
    )
    current_agents = list(agent_result.scalars().all())
    used_indices = {a.instance_index for a in current_agents}

    if new_count < len(current_agents):
        # 需要删除实例：优先删除空闲的（order_by status desc → idle 在前）
        to_remove = current_agents[new_count:]
        for agent in to_remove:
            await db.delete(agent)

    elif new_count > len(current_agents):
        # 需要新增实例：找到可用的最小 instance_index
        for i in range(new_count - len(current_agents)):
            idx = 0
            while idx in used_indices:
                idx += 1
            used_indices.add(idx)
            agent = AgentModel(
                company_role_id=company_role_id,
                instance_index=idx,
            )
            db.add(agent)

    cr.instance_count = new_count
    await db.commit()
    await db.refresh(cr)
    # Load role data
    role_result = await db.execute(select(Role).where(Role.id == cr.role_id))
    role = role_result.scalar_one_or_none()
    return {
        "id": cr.id, "company_id": cr.company_id, "role_id": cr.role_id,
        "instance_count": cr.instance_count, "created_at": cr.created_at, "role": role,
    }


async def remove_company_role(db: AsyncSession, company_role_id: int) -> bool:
    result = await db.execute(select(CompanyRole).where(CompanyRole.id == company_role_id))
    cr = result.scalar_one_or_none()
    if not cr:
        return False
    await db.delete(cr)
    await db.commit()
    return True


# --- Agents ---

async def list_company_agents(db: AsyncSession, company_id: int) -> list[dict]:
    result = await db.execute(
        select(Agent, CompanyRole, Role)
        .join(CompanyRole, Agent.company_role_id == CompanyRole.id)
        .join(Role, CompanyRole.role_id == Role.id)
        .where(CompanyRole.company_id == company_id)
        .order_by(Role.role_key, Agent.instance_index)
    )
    rows = result.all()
    return [
        {
            "id": agent.id,
            "company_role_id": agent.company_role_id,
            "instance_index": agent.instance_index,
            "status": agent.status,
            "current_task_id": agent.current_task_id,
            "last_heartbeat": agent.last_heartbeat,
            "created_at": agent.created_at,
            "role_key": role.role_key,
            "display_name": role.display_name,
        }
        for agent, cr, role in rows
    ]


async def sync_agent_instances(db: AsyncSession, company_role_id: int, target_count: int) -> list[Agent]:
    """Sync agent instances to match target count."""
    # 获取 CompanyRole 信息
    cr_result = await db.execute(
        select(CompanyRole).where(CompanyRole.id == company_role_id)
    )
    cr = cr_result.scalar_one_or_none()
    if not cr:
        return []

    result = await db.execute(
        select(Agent).where(Agent.company_role_id == company_role_id).order_by(Agent.instance_index)
    )
    existing = list(result.scalars().all())
    current_count = len(existing)

    if target_count < current_count:
        # 检查是否有未完成的任务
        has_active = await _check_role_has_active_tasks(db, cr.company_id, cr.role_id)
        if has_active:
            raise ValueError("该角色有未完成的任务，无法减少实例数量")

    if target_count > current_count:
        for i in range(current_count + 1, target_count + 1):
            agent = Agent(company_role_id=company_role_id, instance_index=i, status="idle")
            db.add(agent)
    elif target_count < current_count:
        for agent in existing[target_count:]:
            await db.delete(agent)

    await db.commit()

    result = await db.execute(
        select(Agent).where(Agent.company_role_id == company_role_id).order_by(Agent.instance_index)
    )
    return list(result.scalars().all())


async def _check_role_has_active_tasks(db: AsyncSession, company_id: int, role_id: int) -> bool:
    """检查角色在该公司下是否有未完成的任务"""
    from app.models.task import Task

    # 获取角色信息
    role_result = await db.execute(select(Role).where(Role.id == role_id))
    role = role_result.scalar_one_or_none()
    if not role:
        return False

    # 查找该公司下该 role_key 的活跃任务
    task_result = await db.execute(
        select(Task.id).where(
            Task.company_id == company_id,
            Task.role_key == role.role_key,
            Task.status.in_(["pending", "running"]),
        )
    )
    active_tasks = task_result.all()
    return len(active_tasks) > 0


async def scale_company_role(db: AsyncSession, company_role_id: int, target_count: int) -> None:
    """缩放角色实例数"""
    result = await db.execute(
        select(Agent).where(Agent.company_role_id == company_role_id).order_by(Agent.instance_index)
    )
    existing = list(result.scalars().all())
    current_count = len(existing)

    if target_count > current_count:
        for i in range(current_count + 1, target_count + 1):
            agent = Agent(company_role_id=company_role_id, instance_index=i, status="idle")
            db.add(agent)
    elif target_count < current_count:
        for agent in existing[target_count:]:
            await db.delete(agent)

    await db.commit()

    result = await db.execute(
        select(Agent).where(Agent.company_role_id == company_role_id).order_by(Agent.instance_index)
    )
    return list(result.scalars().all())


async def update_agent_status(db: AsyncSession, agent_id: int, status: str, current_task_id: int | None = None) -> Agent | None:
    from datetime import datetime, timezone
    result = await db.execute(select(Agent).where(Agent.id == agent_id))
    agent = result.scalar_one_or_none()
    if not agent:
        return None
    agent.status = status
    agent.current_task_id = current_task_id
    agent.last_heartbeat = datetime.now()
    await db.commit()
    await db.refresh(agent)
    return agent
