from datetime import datetime
from pydantic import BaseModel


class WorkflowState(BaseModel):
    company_id: int
    stage: str
    analysis_report: str | None = None
    product_doc: str | None = None
    review_approved: bool = False
    errors: dict[str, str] = {}
    failure_reason: str | None = None
    timing_stats: dict | None = None
    token_stats: dict | None = None
    profile_stats: dict | None = None
    role_requirements: list[dict] | None = None


class HumanReview(BaseModel):
    approved: bool
    comment: str = ""


class AnalysisReportUpdate(BaseModel):
    analysis_report: str


class RequirementUpdate(BaseModel):
    requirement: str
    change_summary: str = ""
    mode: str = "append"  # "append" | "replace"


class CompanyVersionOut(BaseModel):
    id: int
    company_id: int
    version: int
    requirement: str
    change_summary: str | None
    created_at: datetime

    model_config = {"from_attributes": True}
