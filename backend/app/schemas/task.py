from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel, Field


class TaskCreate(BaseModel):
    name: str
    description: str = ""
    role_key: str


class TaskUpdate(BaseModel):
    status: str | None = None
    result: str | None = None
    error_message: str | None = None
    assigned_agent_id: int | None = None
    priority: int | None = None


class TaskFeedback(BaseModel):
    feedback: str


class TaskOut(BaseModel):
    id: int
    company_id: int
    parent_task_id: int | None
    assigned_agent_id: int | None
    role_key: str
    name: str
    description: str | None
    status: str
    result: str | None
    error_message: str | None
    priority: int
    iteration_count: int
    max_iterations: int
    retry_count: int = 0
    max_retries: int = 2
    feedback: str | None = None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    execution_report: dict[str, Any] | None = None
    error_type: str | None = None
    quality_score: dict[str, Any] | None = None
    task_type: str = "business"
    open_findings: list[dict[str, Any]] | None = None
    depends_on: list[int] = []

    model_config = {"from_attributes": True}


class BugTaskCreate(BaseModel):
    """手动创建 Bug 修复任务"""
    parent_task_id: int
    description: str
    severity: Literal["critical", "warning", "info"] = "critical"
    impact_files: list[str] = []     # 受影响文件路径
    findings: list[str] = []         # 问题描述列表


class BugTaskOut(BaseModel):
    """Bug 任务详情（含生命周期信息）"""
    id: int
    company_id: int
    parent_task_id: int
    parent_task_name: str | None = None
    name: str
    description: str | None
    status: str
    task_type: str
    severity: str | None = None
    impact_files: list[str] = []
    findings: list[str] = []
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None

    model_config = {"from_attributes": True}


class TaskLifecycle(BaseModel):
    """任务生命周期详情"""
    task: TaskOut
    iterations: int
    duration_ms: int | None = None
    cost_usd: float | None = None
    parent_task_name: str | None = None
    child_bug_tasks: list[str] = []  # 子 Bug 任务名称列表


class FileImpactRequest(BaseModel):
    """批量文件影响分析请求"""
    file_paths: list[str] = Field(..., max_length=50)


class AffectedTask(BaseModel):
    """受影响的任务"""
    task_name: str
    status: str
    role_key: str
    files_written: list[str] = []
    files_edited: list[str] = []


class FileImpactResponse(BaseModel):
    """单文件影响分析结果"""
    changed_file: str
    affected_tasks: list[AffectedTask] = []
    dependent_tasks: list[AffectedTask] = []
    suggested_actions: list[str] = []


class FileImpactIndexEntry(BaseModel):
    """文件索引条目"""
    file_path: str
    task_names: list[str] = []
    task_statuses: list[str] = []


class TaskDecompose(BaseModel):
    """AI 返回的任务拆解结果"""
    tasks: list[dict]  # [{name, role_key, depends_on, description}]
