from datetime import datetime
from sqlalchemy import String, Text, DateTime, Integer, BigInteger, ForeignKey, JSON, func
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base
from app.core.snowflake import snowflake_id


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, default=snowflake_id)
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    parent_task_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=True)
    assigned_agent_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    role_key: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    result: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    iteration_count: Mapped[int] = mapped_column(Integer, default=0)
    max_iterations: Mapped[int] = mapped_column(Integer, default=3)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, default=2)
    feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    design_refs: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON: ["database.md", "tech-stack.md"]
    execution_report: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # 工具调用/迭代/token 等执行统计
    error_type: Mapped[str | None] = mapped_column(String(50), nullable=True)  # LLM_TIMEOUT / LLM_RATE_LIMIT / ...
    quality_score: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # checker 生成的五维度评分
    task_type: Mapped[str] = mapped_column(String(20), default="business")  # business / bug_fix
    open_findings: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # checker 发现的问题列表
    lint_issues: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # lint/类型检查结构化结果: {tool, summary, issues[]}
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    dependencies_as_task = relationship(
        "TaskDependency",
        foreign_keys="TaskDependency.task_id",
        back_populates="task",
        cascade="all, delete-orphan",
    )
    dependencies_as_dep = relationship(
        "TaskDependency",
        foreign_keys="TaskDependency.depends_on",
        back_populates="depends_on_task",
        cascade="all, delete-orphan",
    )


class TaskDependency(Base):
    __tablename__ = "task_dependencies"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, default=snowflake_id)
    task_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False)
    depends_on: Mapped[int] = mapped_column(BigInteger, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    task = relationship("Task", foreign_keys=[task_id], back_populates="dependencies_as_task")
    depends_on_task = relationship("Task", foreign_keys=[depends_on], back_populates="dependencies_as_dep")


class CompanyVersion(Base):
    __tablename__ = "company_versions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, default=snowflake_id)
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    requirement: Mapped[str] = mapped_column(Text, nullable=False)
    change_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class WorkflowReview(Base):
    __tablename__ = "workflow_reviews"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, default=snowflake_id)
    company_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    review_type: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    reviewer_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
