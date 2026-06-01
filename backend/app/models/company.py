from datetime import datetime
from sqlalchemy import String, Text, DateTime, BigInteger, ForeignKey, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base
from app.core.snowflake import snowflake_id


class Role(Base):
    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, default=snowflake_id)
    role_key: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    system_prompt: Mapped[str] = mapped_column(Text, default="")
    model_provider: Mapped[str] = mapped_column(String(50), default="anthropic")
    model_name: Mapped[str] = mapped_column(String(100), default="glm-5.1")
    temperature: Mapped[float] = mapped_column(default=0.5)
    max_tokens: Mapped[int] = mapped_column(default=8192)
    max_instances: Mapped[int] = mapped_column(default=3)
    tools: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    is_preset: Mapped[bool] = mapped_column(default=False)
    api_base: Mapped[str] = mapped_column(String(500), default="")
    api_key: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    company_roles = relationship("CompanyRole", back_populates="role", cascade="all, delete-orphan")


class Company(Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, default=snowflake_id)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    workdir: Mapped[str] = mapped_column(String(200), default="")
    requirement: Mapped[str] = mapped_column(Text, default="")
    analysis_report: Mapped[str | None] = mapped_column(Text, nullable=True)
    product_doc: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    timing_stats: Mapped[dict | None] = mapped_column(JSONB, nullable=True, default=None)
    token_stats: Mapped[dict | None] = mapped_column(JSONB, nullable=True, default=None)
    profile_stats: Mapped[dict | None] = mapped_column(JSONB, nullable=True, default=None)
    project_review: Mapped[dict | None] = mapped_column(JSONB, nullable=True, default=None)  # 项目级审查结果
    role_requirements: Mapped[list | None] = mapped_column(JSONB, nullable=True, default=None)  # 架构师确定的角色需求
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    company_roles = relationship("CompanyRole", back_populates="company", cascade="all, delete-orphan")
    tasks = relationship("Task", cascade="all, delete-orphan")
    workflow_reviews = relationship("WorkflowReview", cascade="all, delete-orphan")
    versions = relationship("CompanyVersion", cascade="all, delete-orphan")
    documents = relationship("Document", cascade="all, delete-orphan")


class CompanyRole(Base):
    __tablename__ = "company_roles"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, default=snowflake_id)
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    role_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("roles.id", ondelete="CASCADE"), nullable=False)
    instance_count: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    company = relationship("Company", back_populates="company_roles")
    role = relationship("Role", back_populates="company_roles")
    agents = relationship("Agent", back_populates="company_role", cascade="all, delete-orphan")


class Agent(Base):
    __tablename__ = "agents"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, default=snowflake_id)
    company_role_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("company_roles.id", ondelete="CASCADE"), nullable=False)
    instance_index: Mapped[int] = mapped_column(nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="idle")
    current_task_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    last_heartbeat: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    company_role = relationship("CompanyRole", back_populates="agents")


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, default=snowflake_id)
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    filename: Mapped[str] = mapped_column(String(500), nullable=False)
    original_name: Mapped[str] = mapped_column(String(500), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    file_path: Mapped[str] = mapped_column(String(1000), nullable=False)  # workdir 内的相对路径
    category: Mapped[str] = mapped_column(String(50), default="reference")  # reference / requirement / design / other
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    company = relationship("Company", back_populates="documents")
