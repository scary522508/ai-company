"""Tests for Pydantic schemas."""
import pytest
from datetime import datetime


# ==================== Company Schemas ====================

class TestCompanySchemas:
    def test_company_create(self):
        from app.schemas.company import CompanyCreate
        data = CompanyCreate(name="TestCo", description="desc")
        assert data.name == "TestCo"
        assert data.description == "desc"
        assert data.requirement == ""

    def test_company_create_defaults(self):
        from app.schemas.company import CompanyCreate
        data = CompanyCreate(name="TestCo")
        assert data.workdir == ""
        assert data.requirement == ""

    def test_company_update_partial(self):
        from app.schemas.company import CompanyUpdate
        data = CompanyUpdate(name="NewName")
        assert data.name == "NewName"
        assert data.description is None

    def test_role_create(self):
        from app.schemas.company import RoleCreate
        data = RoleCreate(role_key="dev", display_name="Developer")
        assert data.role_key == "dev"
        assert data.model_provider == "anthropic"

    def test_role_create_full(self):
        from app.schemas.company import RoleCreate
        data = RoleCreate(
            role_key="dev",
            display_name="Developer",
            system_prompt="Be a dev",
            model_provider="openai",
            model_name="gpt-4",
            temperature=0.7,
            tools=["file_tools", "bash_tools"],
        )
        assert data.model_name == "gpt-4"
        assert len(data.tools) == 2

    def test_role_update(self):
        from app.schemas.company import RoleUpdate
        data = RoleUpdate(temperature=0.8)
        assert data.temperature == 0.8
        assert data.display_name is None

    def test_company_role_create(self):
        from app.schemas.company import CompanyRoleCreate
        data = CompanyRoleCreate(role_id=123, instance_count=2)
        assert data.role_id == 123
        assert data.instance_count == 2

    def test_company_role_create_default_count(self):
        from app.schemas.company import CompanyRoleCreate
        data = CompanyRoleCreate(role_id=123)
        assert data.instance_count == 1


# ==================== Task Schemas ====================

class TestTaskSchemas:
    def test_task_create(self):
        from app.schemas.task import TaskCreate
        data = TaskCreate(name="Task1", role_key="dev")
        assert data.name == "Task1"
        assert data.description == ""

    def test_task_update(self):
        from app.schemas.task import TaskUpdate
        data = TaskUpdate(status="done", result="completed")
        assert data.status == "done"
        assert data.result == "completed"

    def test_task_feedback(self):
        from app.schemas.task import TaskFeedback
        data = TaskFeedback(feedback="Please fix this")
        assert data.feedback == "Please fix this"

    def test_task_decompose(self):
        from app.schemas.task import TaskDecompose
        data = TaskDecompose(tasks=[{"name": "T1", "role_key": "dev"}])
        assert len(data.tasks) == 1

    def test_task_out_defaults(self):
        from app.schemas.task import TaskOut
        data = TaskOut(
            id=1, company_id=1, parent_task_id=None, assigned_agent_id=None,
            role_key="dev", name="T1", description="desc", status="pending",
            result=None, error_message=None, priority=0, iteration_count=0,
            max_iterations=3, retry_count=0, max_retries=2, feedback=None,
            created_at=datetime.utcnow(), started_at=None, completed_at=None,
        )
        assert data.retry_count == 0
        assert data.max_retries == 2
        assert data.depends_on == []


# ==================== Workflow Schemas ====================

class TestWorkflowSchemas:
    def test_workflow_state(self):
        from app.schemas.workflow import WorkflowState
        data = WorkflowState(company_id=1, stage="analyzing")
        assert data.company_id == 1
        assert data.review_approved is False
        assert data.errors == {}
        assert data.failure_reason is None
        assert data.timing_stats is None

    def test_workflow_state_with_timing(self):
        from app.schemas.workflow import WorkflowState
        data = WorkflowState(
            company_id=1, stage="completed",
            timing_stats={"nodes": {"planner": 5000, "executor": 30000}, "total_ms": 35000},
        )
        assert data.timing_stats is not None
        assert data.timing_stats["total_ms"] == 35000
        assert data.timing_stats["nodes"]["planner"] == 5000

    def test_workflow_state_with_errors(self):
        from app.schemas.workflow import WorkflowState
        data = WorkflowState(
            company_id=1, stage="failed",
            errors={"task1": "error msg"},
            failure_reason="task1: error msg",
        )
        assert len(data.errors) == 1

    def test_human_review(self):
        from app.schemas.workflow import HumanReview
        approved = HumanReview(approved=True, comment="LGTM")
        rejected = HumanReview(approved=False)
        assert approved.comment == "LGTM"
        assert rejected.comment == ""

    def test_requirement_update(self):
        from app.schemas.workflow import RequirementUpdate
        data = RequirementUpdate(requirement="New req", change_summary="Added auth", mode="append")
        assert data.mode == "append"
        assert data.change_summary == "Added auth"

    def test_requirement_update_default_mode(self):
        from app.schemas.workflow import RequirementUpdate
        data = RequirementUpdate(requirement="New req")
        assert data.mode == "append"
        assert data.change_summary == ""

    def test_analysis_report_update(self):
        from app.schemas.workflow import AnalysisReportUpdate
        data = AnalysisReportUpdate(analysis_report="New report content")
        assert data.analysis_report == "New report content"

    def test_company_version_out(self):
        from app.schemas.workflow import CompanyVersionOut
        data = CompanyVersionOut(
            id=1, company_id=1, version=2,
            requirement="req v2", change_summary="added",
            created_at=datetime.utcnow(),
        )
        assert data.version == 2
