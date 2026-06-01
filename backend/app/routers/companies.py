from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services import company_service
from app.schemas.company import DocumentUpdate
from app.schemas.company import CompanyCreate, CompanyUpdate, CompanyOut

router = APIRouter(prefix="/api/companies", tags=["companies"])


@router.post("", response_model=CompanyOut)
async def create_company(data: CompanyCreate, db: AsyncSession = Depends(get_db)):
    return await company_service.create_company(db, name=data.name, description=data.description, workdir=data.workdir, requirement=data.requirement)


@router.get("", response_model=list[CompanyOut])
async def list_companies(db: AsyncSession = Depends(get_db)):
    return await company_service.list_companies(db)


@router.get("/{company_id}", response_model=CompanyOut)
async def get_company(company_id: int, db: AsyncSession = Depends(get_db)):
    company = await company_service.get_company(db, company_id)
    if not company:
        raise HTTPException(404, "Company not found")
    return company


@router.put("/{company_id}", response_model=CompanyOut)
async def update_company(company_id: int, data: CompanyUpdate, db: AsyncSession = Depends(get_db)):
    company = await company_service.update_company(db, company_id, **data.model_dump(exclude_none=True))
    if not company:
        raise HTTPException(404, "Company not found")
    return company


@router.delete("/{company_id}")
async def delete_company(company_id: int, db: AsyncSession = Depends(get_db)):
    company = await company_service.get_company(db, company_id)
    if not company:
        raise HTTPException(404, "Company not found")

    # 仅在项目正在执行时检查活跃任务
    active_statuses = ("analyzing", "awaiting_review", "decomposing", "executing", "approved", "conflict_review")
    if company.status in active_statuses:
        from sqlalchemy import select, func
        from app.models.task import Task
        running_count = await db.execute(
            select(func.count()).select_from(Task).where(
                Task.company_id == company_id,
                Task.status.in_(["running", "pending", "revision_requested"]),
            )
        )
        count = running_count.scalar() or 0
        if count > 0:
            raise HTTPException(400, "项目正在执行中，请先取消或等待完成后再删除")

    deleted = await company_service.delete_company(db, company_id)
    if not deleted:
        raise HTTPException(404, "Company not found")
    return {"ok": True}


@router.post("/{company_id}/documents")
async def upload_document(
    company_id: int,
    file: UploadFile = File(...),
    category: str = Form("reference"),
    description: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    """上传文档到项目工作目录，供任务执行时参考。"""
    import os
    import shutil
    from app.models.company import Document
    from app.core.snowflake import snowflake_id

    company = await company_service.get_company(db, company_id)
    if not company:
        raise HTTPException(404, "Company not found")

    workdir = company.workdir or ""
    if not workdir:
        raise HTTPException(400, "项目未设置工作目录")

    # 读取文件内容
    content = await file.read()
    if len(content) > 10 * 1024 * 1024:  # 10MB 限制
        raise HTTPException(400, "文件大小不能超过 10MB")

    # 保存到 workdir/docs/uploads/
    upload_dir = os.path.join(workdir, "docs", "uploads")
    os.makedirs(upload_dir, exist_ok=True)

    # 安全文件名：避免路径遍历
    safe_name = os.path.basename(file.filename or "unnamed")
    file_path = f"docs/uploads/{safe_name}"
    abs_path = os.path.join(workdir, file_path)

    # 避免覆盖：同名文件加后缀
    if os.path.exists(abs_path):
        name, ext = os.path.splitext(safe_name)
        counter = 1
        while os.path.exists(os.path.join(workdir, f"docs/uploads/{name}_{counter}{ext}")):
            counter += 1
        file_path = f"docs/uploads/{name}_{counter}{ext}"
        abs_path = os.path.join(workdir, file_path)

    with open(abs_path, "wb") as f:
        f.write(content)

    # 创建 DB 记录
    doc = Document(
        id=snowflake_id(),
        company_id=company_id,
        filename=os.path.basename(file_path),
        original_name=file.filename or "unnamed",
        content_type=file.content_type or "application/octet-stream",
        size_bytes=len(content),
        file_path=file_path,
        category=category,
        description=description,
    )
    db.add(doc)
    await db.commit()
    await db.refresh(doc)

    return {
        "id": str(doc.id),
        "filename": doc.filename,
        "original_name": doc.original_name,
        "content_type": doc.content_type,
        "size_bytes": doc.size_bytes,
        "file_path": doc.file_path,
        "category": doc.category,
        "created_at": doc.created_at.isoformat() if doc.created_at else None,
    }


@router.get("/{company_id}/documents")
async def list_documents(company_id: int, db: AsyncSession = Depends(get_db)):
    """列出项目上传的所有文档。"""
    from sqlalchemy import select
    from app.models.company import Document

    company = await company_service.get_company(db, company_id)
    if not company:
        raise HTTPException(404, "Company not found")

    result = await db.execute(
        select(Document).where(Document.company_id == company_id).order_by(Document.created_at.desc())
    )
    docs = result.scalars().all()
    return [
        {
            "id": str(d.id),
            "filename": d.filename,
            "original_name": d.original_name,
            "content_type": d.content_type,
            "size_bytes": d.size_bytes,
            "file_path": d.file_path,
            "category": d.category,
            "description": d.description,
            "version": d.version,
            "created_at": d.created_at.isoformat() if d.created_at else None,
        }
        for d in docs
    ]


@router.delete("/{company_id}/documents/{document_id}")
async def delete_document(company_id: int, document_id: int, db: AsyncSession = Depends(get_db)):
    """删除上传的文档（同时删除文件）。"""
    import os
    from sqlalchemy import select
    from app.models.company import Document, Company

    result = await db.execute(
        select(Document).where(Document.id == document_id, Document.company_id == company_id)
    )
    doc = result.scalar_one_or_none()
    if not doc:
        raise HTTPException(404, "Document not found")

    # 删除文件
    company = await company_service.get_company(db, company_id)
    if company and company.workdir:
        abs_path = os.path.join(company.workdir, doc.file_path)
        if os.path.isfile(abs_path):
            os.remove(abs_path)

    await db.delete(doc)
    await db.commit()
    return {"ok": True}


@router.put("/{company_id}/documents/{document_id}")
async def update_document(
    company_id: int,
    document_id: int,
    data: DocumentUpdate,
    db: AsyncSession = Depends(get_db),
):
    """更新文档元数据（分类、描述）。"""
    from sqlalchemy import select
    from app.models.company import Document

    result = await db.execute(
        select(Document).where(Document.id == document_id, Document.company_id == company_id)
    )
    doc = result.scalar_one_or_none()
    if not doc:
        raise HTTPException(404, "Document not found")

    if data.category is not None:
        doc.category = data.category
    if data.description is not None:
        doc.description = data.description
    await db.commit()
    await db.refresh(doc)

    return {
        "id": str(doc.id),
        "filename": doc.filename,
        "original_name": doc.original_name,
        "content_type": doc.content_type,
        "size_bytes": doc.size_bytes,
        "file_path": doc.file_path,
        "category": doc.category,
        "description": doc.description,
        "version": doc.version,
        "created_at": doc.created_at.isoformat() if doc.created_at else None,
    }
