import json
from typing import Any
from fastapi import WebSocket
import asyncio


class ConnectionManager:
    def __init__(self):
        # company_id -> set of WebSocket connections
        self.active_connections: dict[str, set[WebSocket]] = {}

    async def connect(self, websocket: WebSocket, company_id: str):
        await websocket.accept()
        if company_id not in self.active_connections:
            self.active_connections[company_id] = set()
        self.active_connections[company_id].add(websocket)

    def disconnect(self, websocket: WebSocket, company_id: str):
        if company_id in self.active_connections:
            self.active_connections[company_id].discard(websocket)
            if not self.active_connections[company_id]:
                del self.active_connections[company_id]

    async def broadcast_to_company(self, company_id: str, event: str, data: Any):
        if company_id not in self.active_connections:
            return
        message = json.dumps({"event": event, "data": data}, ensure_ascii=False)
        dead = set()
        for ws in self.active_connections[company_id]:
            try:
                await ws.send_text(message)
            except Exception:
                dead.add(ws)
        for ws in dead:
            self.active_connections[company_id].discard(ws)

    async def send_to_all(self, event: str, data: Any):
        for company_id in list(self.active_connections.keys()):
            await self.broadcast_to_company(company_id, event, data)


manager = ConnectionManager()
