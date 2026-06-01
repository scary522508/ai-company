"""Tests for service layer: company_service, task_service, workflow_service, log_service."""
import pytest
from unittest.mock import AsyncMock, patch
from sqlalchemy import select


# ==================== Company Service ====================

class TestCompanyService:
    @pytest.mark.asyncio
    async def test_list_companies(self, db_session):
        from app.services.company_service import list_companies
        from app.models.company import Company
        company = Company(name="C1", workdir="w1")
        db_session.add(company)
        await db_session.commit()

        companies = await list_companies(db_session)
        assert len(companies) >= 1
        assert any(c.name == "C1" for c in companies)

    @pytest.mark.asyncio
    async def test_get_company(self, db_session):
        from app.services.company_service import get_company
        from app.models.company import Company
        company = Company(name="C1", workdir="w1")
        db_session.add(company)
        await db_session.commit()
        await db_session.refresh(company)

        found = await get_company(db_session, company.id)
        assert found is not None
        assert found.name == "C1"

    @pytest.mark.asyncio
    async def test_get_company_not_found(self, db_session):
        from app.services.company_service import get_company
        found = await get_company(db_session, 99999)
        assert found is None

    @pytest.mark.asyncio
    async def test_create_company(self, db_session):
        from app.services.company_service import create_company
        with patch("app.services.company_service.ensure_workspace_dir", return_value="/abs/path"):
            company = await create_company(db_session, name="NewCo", description="desc")
        assert company.name == "NewCo"
        assert company.id > 0

    @pytest.mark.asyncio
    async def test_update_company(self, db_session):
        from app.services.company_service import create_company, update_company
        with patch("app.services.company_service.ensure_workspace_dir", return_value="/abs/path"):
            company = await create_company(db_session, name="Co1")
        updated = await update_company(db_session, company.id, name="Co2")
        assert updated.name == "Co2"

    @pytest.mark.asyncio
    async def test_delete_company(self, db_session):
        from app.services.company_service import create_company, delete_company, get_company
        with patch("app.services.company_service.ensure_workspace_dir", return_value="/abs/path"):
            company = await create_company(db_session, name="DelCo")
        await delete_company(db_session, company.id)
        assert await get_company(db_session, company.id) is None

    @pytest.mark.asyncio
    async def test_delete_company_not_found(self, db_session):
        from app.services.company_service import delete_company
        result = await delete_company(db_session, 99999)
        assert result is False


# ==================== Role Service ====================

class TestRoleService:
    @pytest.mark.asyncio
    async def test_list_roles(self, db_session):
        from app.services.company_service import list_roles
        from app.models.company import Role
        role = Role(role_key="test_role", display_name="Test")
        db_session.add(role)
        await db_session.commit()

        roles = await list_roles(db_session)
        assert len(roles) >= 1

    @pytest.mark.asyncio
    async def test_create_role(self, db_session):
        from app.services.company_service import create_role
        role = await create_role(db_session, role_key="new_role", display_name="New Role")
        assert role.role_key == "new_role"
        assert role.id > 0

    @pytest.mark.asyncio
    async def test_update_role(self, db_session):
        from app.services.company_service import create_role, update_role
        role = await create_role(db_session, role_key="upd_role", display_name="Old")
        updated = await update_role(db_session, role.id, display_name="New")
        assert updated.display_name == "New"

    @pytest.mark.asyncio
    async def test_delete_role(self, db_session):
        from app.services.company_service import create_role, delete_role, get_role
        role = await create_role(db_session, role_key="del_role", display_name="Del")
        await delete_role(db_session, role.id)
        assert await get_role(db_session, role.id) is None


# ==================== Task Service ====================

class TestTaskService:
    @pytest.mark.asyncio
    async def test_list_tasks_empty(self, db_session):
        from app.services.task_service import list_tasks
        tasks = await list_tasks(db_session, company_id=99999)
        assert tasks == []

    @pytest.mark.asyncio
    async def test_create_task(self, db_session):
        from app.services.task_service import create_task
        from app.models.company import Company
        from app.core.snowflake import snowflake_id
        company = Company(id=snowflake_id(), name="C", workdir="w")
        db_session.add(company)
        await db_session.flush()

        task = await create_task(db_session, company.id, "Task1", "dev", "desc")
        assert task.name == "Task1"
        assert task.status == "pending"

    @pytest.mark.asyncio
    async def test_create_tasks_with_dependencies(self, db_session, sample_task_data):
        from app.services.task_service import create_tasks_with_dependencies
        from app.models.company import Company
        from app.core.snowflake import snowflake_id
        company = Company(id=snowflake_id(), name="C", workdir="w")
        db_session.add(company)
        await db_session.flush()

        tasks = await create_tasks_with_dependencies(db_session, company.id, sample_task_data)
        assert len(tasks) == 3
        names = {t.name for t in tasks}
        assert "Design DB Schema" in names
        assert "Implement API" in names

    @pytest.mark.asyncio
    async def test_cancel_task(self, db_session):
        from app.services.task_service import create_task, cancel_task
        from app.models.company import Company
        from app.core.snowflake import snowflake_id
        company = Company(id=snowflake_id(), name="C", workdir="w")
        db_session.add(company)
        await db_session.flush()

        task = await create_task(db_session, company.id, "T1", "dev")
        cancelled = await cancel_task(db_session, task.id)
        assert cancelled.status == "cancelled"

    @pytest.mark.asyncio
    async def test_cancel_already_done_task(self, db_session):
        from app.services.task_service import create_task, cancel_task, update_task
        from app.models.company import Company
        from app.core.snowflake import snowflake_id
        company = Company(id=snowflake_id(), name="C", workdir="w")
        db_session.add(company)
        await db_session.flush()

        task = await create_task(db_session, company.id, "T1", "dev")
        await update_task(db_session, task.id, status="done")
        result = await cancel_task(db_session, task.id)
        assert result.status == "done"

    @pytest.mark.asyncio
    async def test_reset_task(self, db_session):
        from app.services.task_service import create_task, reset_task, update_task
        from app.models.company import Company
        from app.core.snowflake import snowflake_id
        company = Company(id=snowflake_id(), name="C", workdir="w")
        db_session.add(company)
        await db_session.flush()

        task = await create_task(db_session, company.id, "T1", "dev")
        await update_task(db_session, task.id, status="done", result="old")
        reset = await reset_task(db_session, task.id)
        assert reset.status == "pending"
        assert reset.result is None

    @pytest.mark.asyncio
    async def test_submit_feedback(self, db_session):
        from app.services.task_service import create_task, submit_feedback, update_task
        from app.models.company import Company
        from app.core.snowflake import snowflake_id
        company = Company(id=snowflake_id(), name="C", workdir="w")
        db_session.add(company)
        await db_session.flush()

        task = await create_task(db_session, company.id, "T1", "dev")
        await update_task(db_session, task.id, status="done", result="work")
        updated = await submit_feedback(db_session, task.id, "Please fix the API")
        assert updated.status == "revision_requested"
        assert updated.feedback == "Please fix the API"

    @pytest.mark.asyncio
    async def test_submit_feedback_non_done_raises(self, db_session):
        from app.services.task_service import create_task, submit_feedback
        from app.models.company import Company
        from app.core.snowflake import snowflake_id
        company = Company(id=snowflake_id(), name="C", workdir="w")
        db_session.add(company)
        await db_session.flush()

        task = await create_task(db_session, company.id, "T1", "dev")
        with pytest.raises(ValueError, match="只能对已完成"):
            await submit_feedback(db_session, task.id, "fix it")

    @pytest.mark.asyncio
    async def test_get_dependency_graph(self, db_session, sample_task_data):
        from app.services.task_service import create_tasks_with_dependencies, get_dependency_graph
        from app.models.company import Company
        from app.core.snowflake import snowflake_id
        company = Company(id=snowflake_id(), name="C", workdir="w")
        db_session.add(company)
        await db_session.flush()

        await create_tasks_with_dependencies(db_session, company.id, sample_task_data)
        graph = await get_dependency_graph(db_session, company.id)
        assert "nodes" in graph
        assert "edges" in graph
        assert len(graph["nodes"]) == 3
        assert len(graph["edges"]) == 2  # Implement API -> Design DB Schema, Write Tests -> Implement API


# ==================== Workflow Service ====================

class TestWorkflowService:
    @pytest.mark.asyncio
    async def test_update_company_status(self, db_session):
        from app.services.workflow_service import update_company_status
        from app.models.company import Company
        company = Company(name="C", workdir="w")
        db_session.add(company)
        await db_session.commit()
        await db_session.refresh(company)

        updated = await update_company_status(db_session, company.id, "analyzing")
        assert updated.status == "analyzing"

    @pytest.mark.asyncio
    async def test_submit_review(self, db_session):
        from app.services.workflow_service import submit_review
        from app.models.company import Company
        from app.core.snowflake import snowflake_id
        company = Company(id=snowflake_id(), name="C", workdir="w")
        db_session.add(company)
        await db_session.flush()

        review = await submit_review(db_session, company.id, "analysis_report", approved=True, comment="LGTM")
        assert review.status == "approved"
        assert review.reviewer_comment == "LGTM"

    @pytest.mark.asyncio
    async def test_get_latest_review(self, db_session):
        from app.services.workflow_service import submit_review, get_latest_review
        from app.models.company import Company
        from app.core.snowflake import snowflake_id
        company = Company(id=snowflake_id(), name="C", workdir="w")
        db_session.add(company)
        await db_session.flush()

        r1 = await submit_review(db_session, company.id, "type1", approved=True)
        await db_session.flush()
        # Manually set created_at to ensure ordering
        from datetime import datetime, timedelta
        r1.created_at = datetime.utcnow() - timedelta(seconds=1)
        await db_session.flush()

        r2 = await submit_review(db_session, company.id, "type2", approved=False)
        await db_session.flush()

        latest = await get_latest_review(db_session, company.id)
        assert latest is not None
        assert latest.id == r2.id
        assert latest.status == "rejected"

    @pytest.mark.asyncio
    async def test_update_requirement(self, db_session):
        from app.services.workflow_service import update_requirement
        from app.models.company import Company
        company = Company(name="C", workdir="w", requirement="Original req")
        db_session.add(company)
        await db_session.commit()
        await db_session.refresh(company)

        result = await update_requirement(db_session, company.id, "New feature", mode="append")
        assert result["version"] == 1
        assert "New feature" in result["requirement"]
        assert "Original req" in result["requirement"]

    @pytest.mark.asyncio
    async def test_update_requirement_replace(self, db_session):
        from app.services.workflow_service import update_requirement
        from app.models.company import Company
        company = Company(name="C", workdir="w", requirement="Old")
        db_session.add(company)
        await db_session.commit()
        await db_session.refresh(company)

        result = await update_requirement(db_session, company.id, "New only", mode="replace")
        assert result["requirement"] == "New only"
        assert "Old" not in result["requirement"]

    @pytest.mark.asyncio
    async def test_list_company_versions(self, db_session):
        from app.services.workflow_service import update_requirement, list_company_versions
        from app.models.company import Company
        company = Company(name="C", workdir="w", requirement="V0")
        db_session.add(company)
        await db_session.commit()
        await db_session.refresh(company)

        await update_requirement(db_session, company.id, "V1 addition")
        await update_requirement(db_session, company.id, "V2 addition")

        versions = await list_company_versions(db_session, company.id)
        assert len(versions) == 2


# ==================== Log Service ====================

class TestLogService:
    @pytest.mark.asyncio
    async def test_create_log(self, db_session):
        from app.services.log_service import create_log
        from app.models.company import Company
        from app.core.snowflake import snowflake_id
        company = Company(id=snowflake_id(), name="LogCo", workdir="/tmp")
        db_session.add(company)
        await db_session.flush()
        log = await create_log(db_session, company.id, "Test log", level="info")
        assert log.message == "Test log"
        assert log.level == "info"

    @pytest.mark.asyncio
    async def test_list_logs(self, db_session):
        from app.services.log_service import create_log, list_logs
        from app.models.company import Company
        from app.core.snowflake import snowflake_id
        company = Company(id=snowflake_id(), name="LogCo", workdir="/tmp")
        db_session.add(company)
        await db_session.flush()
        await create_log(db_session, company.id, "log1")
        await create_log(db_session, company.id, "log2")
        logs = await list_logs(db_session, company.id)
        assert len(logs) == 2

    @pytest.mark.asyncio
    async def test_list_logs_with_limit(self, db_session):
        from app.services.log_service import create_log, list_logs
        from app.models.company import Company
        from app.core.snowflake import snowflake_id
        company = Company(id=snowflake_id(), name="LogCo", workdir="/tmp")
        db_session.add(company)
        await db_session.flush()
        for i in range(10):
            await create_log(db_session, company.id, f"log{i}")
        logs = await list_logs(db_session, company.id, limit=5)
        assert len(logs) == 5
