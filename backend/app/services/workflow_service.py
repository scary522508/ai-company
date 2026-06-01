from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.company import Company
from app.models.task import CompanyVersion, WorkflowReview
from datetime import datetime, timezone


async def get_company(db: AsyncSession, company_id: int) -> Company | None:
    result = await db.execute(select(Company).where(Company.id == company_id))
    return result.scalar_one_or_none()


async def update_company_status(db: AsyncSession, company_id: int, status: str) -> Company | None:
    company = await get_company(db, company_id)
    if not company:
        return None
    company.status = status
    await db.commit()
    await db.refresh(company)
    return company


async def update_company_analysis(db: AsyncSession, company_id: int, analysis_report: str, product_doc: str | None = None) -> Company | None:
    company = await get_company(db, company_id)
    if not company:
        return None
    company.analysis_report = analysis_report
    if product_doc:
        company.product_doc = product_doc
    await db.commit()
    await db.refresh(company)
    return company


async def update_company_timing(db: AsyncSession, company_id: int, timing_stats: dict) -> Company | None:
    company = await get_company(db, company_id)
    if not company:
        return None
    company.timing_stats = timing_stats
    await db.commit()
    await db.refresh(company)
    return company


async def update_company_token_stats(db: AsyncSession, company_id: int, token_stats: dict) -> Company | None:
    company = await get_company(db, company_id)
    if not company:
        return None
    company.token_stats = token_stats
    await db.commit()
    await db.refresh(company)
    return company


async def update_company_profile_stats(db: AsyncSession, company_id: int, profile_stats: dict) -> Company | None:
    company = await get_company(db, company_id)
    if not company:
        return None
    company.profile_stats = profile_stats
    await db.commit()
    await db.refresh(company)
    return company


# --- Requirement Versioning ---

async def update_requirement(
    db: AsyncSession,
    company_id: int,
    new_requirement: str,
    change_summary: str = "",
    mode: str = "append",
) -> dict:
    """更新/补充公司需求，自动创建版本快照"""
    company = await get_company(db, company_id)
    if not company:
        raise ValueError("Company not found")

    result = await db.execute(
        select(func.max(CompanyVersion.version)).where(CompanyVersion.company_id == company_id)
    )
    max_version = result.scalar() or 0
    new_version = max_version + 1

    old_requirement = company.requirement

    if mode == "append":
        updated_requirement = (
            f"{old_requirement}\n\n"
            f"--- 追加需求 (v{new_version}) ---\n"
            f"{new_requirement}"
        )
    else:
        updated_requirement = new_requirement

    version = CompanyVersion(
        company_id=company_id,
        version=new_version,
        requirement=updated_requirement,
        change_summary=change_summary or f"{'追加' if mode == 'append' else '替换'}需求 (v{new_version})",
    )
    db.add(version)

    company.requirement = updated_requirement
    company.updated_at = datetime.now()
    await db.commit()
    await db.refresh(company)
    await db.refresh(version)

    return {
        "version": new_version,
        "requirement": updated_requirement,
        "mode": mode,
    }


async def list_company_versions(db: AsyncSession, company_id: int) -> list[CompanyVersion]:
    result = await db.execute(
        select(CompanyVersion)
        .where(CompanyVersion.company_id == company_id)
        .order_by(CompanyVersion.version)
    )
    return list(result.scalars().all())


# --- Human Review ---

async def submit_review(db: AsyncSession, company_id: int, review_type: str, approved: bool, comment: str = "") -> WorkflowReview:
    review = WorkflowReview(
        company_id=company_id,
        review_type=review_type,
        status="approved" if approved else "rejected",
        reviewer_comment=comment,
        reviewed_at=datetime.now(),
    )
    db.add(review)
    await db.commit()
    await db.refresh(review)
    return review


async def get_latest_review(db: AsyncSession, company_id: int, review_type: str | None = None) -> WorkflowReview | None:
    query = select(WorkflowReview).where(WorkflowReview.company_id == company_id)
    if review_type:
        query = query.where(WorkflowReview.review_type == review_type)
    query = query.order_by(WorkflowReview.created_at.desc())
    result = await db.execute(query)
    return result.scalars().first()
