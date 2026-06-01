"""Tests for WebSocket module: manager and events."""
import pytest
from unittest.mock import AsyncMock, MagicMock


# ==================== ConnectionManager ====================

class TestConnectionManager:
    def test_initial_state(self):
        from app.websocket.manager import ConnectionManager
        mgr = ConnectionManager()
        assert mgr.active_connections == {}

    @pytest.mark.asyncio
    async def test_connect(self):
        from app.websocket.manager import ConnectionManager
        mgr = ConnectionManager()
        ws = MagicMock()
        ws.accept = AsyncMock()

        await mgr.connect(ws, "company_1")
        assert "company_1" in mgr.active_connections
        assert ws in mgr.active_connections["company_1"]

    @pytest.mark.asyncio
    async def test_disconnect(self):
        from app.websocket.manager import ConnectionManager
        mgr = ConnectionManager()
        ws = MagicMock()
        ws.accept = AsyncMock()
        await mgr.connect(ws, "company_1")

        mgr.disconnect(ws, "company_1")
        assert ws not in mgr.active_connections.get("company_1", set())

    @pytest.mark.asyncio
    async def test_disconnect_removes_empty_company(self):
        from app.websocket.manager import ConnectionManager
        mgr = ConnectionManager()
        ws = MagicMock()
        ws.accept = AsyncMock()
        await mgr.connect(ws, "company_1")
        mgr.disconnect(ws, "company_1")
        assert "company_1" not in mgr.active_connections

    @pytest.mark.asyncio
    async def test_broadcast_to_company(self):
        from app.websocket.manager import ConnectionManager
        mgr = ConnectionManager()
        ws1 = MagicMock()
        ws1.accept = AsyncMock()
        ws1.send_text = AsyncMock()
        ws2 = MagicMock()
        ws2.accept = AsyncMock()
        ws2.send_text = AsyncMock()

        await mgr.connect(ws1, "company_1")
        await mgr.connect(ws2, "company_1")

        await mgr.broadcast_to_company("company_1", "test:event", {"data": "value"})
        ws1.send_text.assert_called_once()
        ws2.send_text.assert_called_once()

        # Verify JSON structure
        import json
        call_args = ws1.send_text.call_args[0][0]
        msg = json.loads(call_args)
        assert msg["event"] == "test:event"
        assert msg["data"] == {"data": "value"}

    @pytest.mark.asyncio
    async def test_broadcast_no_connections(self):
        """Broadcasting to non-existent company should not raise."""
        from app.websocket.manager import ConnectionManager
        mgr = ConnectionManager()
        await mgr.broadcast_to_company("nonexistent", "event", {})  # Should not raise

    @pytest.mark.asyncio
    async def test_broadcast_removes_dead_connections(self):
        from app.websocket.manager import ConnectionManager
        mgr = ConnectionManager()
        ws_ok = MagicMock()
        ws_ok.accept = AsyncMock()
        ws_ok.send_text = AsyncMock()
        ws_dead = MagicMock()
        ws_dead.accept = AsyncMock()
        ws_dead.send_text = AsyncMock(side_effect=Exception("connection lost"))

        await mgr.connect(ws_ok, "company_1")
        await mgr.connect(ws_dead, "company_1")

        await mgr.broadcast_to_company("company_1", "event", {})
        assert ws_ok in mgr.active_connections["company_1"]
        assert ws_dead not in mgr.active_connections["company_1"]

    @pytest.mark.asyncio
    async def test_send_to_all(self):
        from app.websocket.manager import ConnectionManager
        mgr = ConnectionManager()
        ws1 = MagicMock()
        ws1.accept = AsyncMock()
        ws1.send_text = AsyncMock()
        ws2 = MagicMock()
        ws2.accept = AsyncMock()
        ws2.send_text = AsyncMock()

        await mgr.connect(ws1, "company_1")
        await mgr.connect(ws2, "company_2")

        await mgr.send_to_all("global:event", {"msg": "hi"})
        assert ws1.send_text.called
        assert ws2.send_text.called


# ==================== Event Emitters ====================

class TestEventEmitters:
    @pytest.mark.asyncio
    async def test_emit_workflow_stage(self):
        from app.websocket.events import emit_workflow_stage
        from app.websocket.manager import manager
        with patch.object(manager, "broadcast_to_company", new_callable=AsyncMock) as mock_bc:
            await emit_workflow_stage("123", "analyzing")
            mock_bc.assert_called_once()
            args = mock_bc.call_args[0]
            assert args[0] == "123"
            assert args[1] == "workflow:stage"
            assert args[2]["stage"] == "analyzing"

    @pytest.mark.asyncio
    async def test_emit_task_updated(self):
        from app.websocket.events import emit_task_updated
        from app.websocket.manager import manager
        with patch.object(manager, "broadcast_to_company", new_callable=AsyncMock) as mock_bc:
            await emit_task_updated("123", "task_id_1", status="done", result="output")
            mock_bc.assert_called_once()
            data = mock_bc.call_args[0][2]
            assert data["task_id"] == "task_id_1"
            assert data["status"] == "done"

    @pytest.mark.asyncio
    async def test_emit_log_entry(self):
        from app.websocket.events import emit_log_entry
        from app.websocket.manager import manager
        with patch.object(manager, "broadcast_to_company", new_callable=AsyncMock) as mock_bc:
            await emit_log_entry("123", 1001, "Building...", "info")
            mock_bc.assert_called_once()
            data = mock_bc.call_args[0][2]
            assert data["agent_id"] == "1001"
            assert data["message"] == "Building..."

    @pytest.mark.asyncio
    async def test_emit_execution_completed(self):
        from app.websocket.events import emit_execution_completed
        from app.websocket.manager import manager
        with patch.object(manager, "broadcast_to_company", new_callable=AsyncMock) as mock_bc:
            await emit_execution_completed("123", {"total_tasks": 5, "completed": 5})
            mock_bc.assert_called_once()
            data = mock_bc.call_args[0][2]
            assert data["summary"]["total_tasks"] == 5

    @pytest.mark.asyncio
    async def test_emit_review_required(self):
        from app.websocket.events import emit_review_required
        from app.websocket.manager import manager
        with patch.object(manager, "broadcast_to_company", new_callable=AsyncMock) as mock_bc:
            await emit_review_required("123", "analysis_report", "Review content")
            mock_bc.assert_called_once()
            data = mock_bc.call_args[0][2]
            assert data["review_type"] == "analysis_report"


# Helper for patch.object
class patch:
    @staticmethod
    def object(obj, name, new_callable=None):
        import unittest.mock
        if new_callable:
            return unittest.mock.patch.object(obj, name, new_callable=new_callable)
        return unittest.mock.patch.object(obj, name)
