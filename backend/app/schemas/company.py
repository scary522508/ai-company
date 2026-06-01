from datetime import datetime
from pydantic import BaseModel


# --- Role ---
class RoleOut(BaseModel):
    id: int
    role_key: str
    display_name: str
    system_prompt: str
    model_provider: str
    model_name: str
    temperature: float
    max_instances: int
    tools: list[str]
    is_preset: bool
    api_base: str
    api_key: str
    created_at: datetime

    model_config = {"from_attributes": True}


class RoleCreate(BaseModel):
    role_key: str
    display_name: str
    system_prompt: str = ""
    model_provider: str = "anthropic"
    model_name: str = "glm-5.1"
    temperature: float = 0.5
    max_instances: int = 3
    tools: list[str] = []
    api_base: str = ""
    api_key: str = ""


class RoleUpdate(BaseModel):
    display_name: str | None = None
    system_prompt: str | None = None
    model_provider: str | None = None
    model_name: str | None = None
    temperature: float | None = None
    max_instances: int | None = None
    tools: list[str] | None = None
    api_base: str | None = None
    api_key: str | None = None


# --- Company ---
class CompanyCreate(BaseModel):
    name: str
    description: str = ""
    workdir: str = ""
    requirement: str = ""


class CompanyUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    workdir: str | None = None
    status: str | None = None
    requirement: str | None = None


class CompanyOut(BaseModel):
    id: int
    name: str
    description: str
    workdir: str
    requirement: str = ""
    analysis_report: str | None = None
    product_doc: str | None = None
    status: str
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


# --- CompanyRole ---
class CompanyRoleOut(BaseModel):
    id: int
    company_id: int
    role_id: int
    instance_count: int
    created_at: datetime
    role: RoleOut | None = None

    model_config = {"from_attributes": True}


class DocumentUpdate(BaseModel):
    category: str | None = None
    description: str | None = None


class DocumentOut(BaseModel):
    id: str
    filename: str
    original_name: str
    content_type: str
    size_bytes: int
    file_path: str
    category: str
    description: str | None
    version: int
    created_at: str | None

    model_config = {"from_attributes": True}


class CompanyRoleCreate(BaseModel):
    role_id: int
    instance_count: int = 1


class CompanyRoleUpdate(BaseModel):
    instance_count: int


# --- Agent ---
class AgentOut(BaseModel):
    id: int
    company_role_id: int
    instance_index: int
    status: str
    current_task_id: int | None
    last_heartbeat: datetime | None
    created_at: datetime
    role_key: str | None = None
    display_name: str | None = None

    model_config = {"from_attributes": True}
