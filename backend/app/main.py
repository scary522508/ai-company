import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

# 确保 .env 在所有模块之前加载
from dotenv import load_dotenv, find_dotenv
_env_path = find_dotenv()
load_dotenv(_env_path)

# 配置 logging 格式（控制台 + 文件）
LOG_FORMAT = "%(asctime)s [%(name)s] %(levelname)s: %(message)s"
LOG_DATE_FORMAT = "%H:%M:%S"
logging.basicConfig(
    level=logging.INFO,
    format=LOG_FORMAT,
    datefmt=LOG_DATE_FORMAT,
)

# 文件日志：写入 logs/ 目录，按启动时间命名，单文件最大 50MB，保留 5 个
_logs_dir = Path(__file__).resolve().parent.parent / "logs"
_logs_dir.mkdir(exist_ok=True)
_log_filename = _logs_dir / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
_file_handler = RotatingFileHandler(
    _log_filename, maxBytes=50 * 1024 * 1024, backupCount=5, encoding="utf-8"
)
_file_handler.setLevel(logging.INFO)
_file_handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT))
logging.getLogger().addHandler(_file_handler)
print(f"[ENV] .env 路径: {_env_path}")
print(f"[LOG] 日志文件: {_log_filename}")


import yaml
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.routers import companies, roles, agents, tasks, workflow, logs
from app.websocket.manager import manager
# Ensure all models are registered for relationship resolution
from app.models import company, task, log  # noqa: F401
from app.database import async_session

logger = logging.getLogger(__name__)

# JavaScript Number.MAX_SAFE_INTEGER = 2^53 - 1
_MAX_SAFE_INT = 9007199254740991


def _convert_large_ints(obj: Any) -> Any:
    """递归将超过 JS 安全整数范围的 int 转为 str，防止前端精度丢失"""
    if isinstance(obj, int) and not isinstance(obj, bool):
        if abs(obj) > _MAX_SAFE_INT:
            return str(obj)
        return obj
    if isinstance(obj, dict):
        return {k: _convert_large_ints(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_convert_large_ints(v) for v in obj]
    return obj


class SafeIntJSONResponse(JSONResponse):
    """JSON 响应：自动将超大整数序列化为字符串，避免前端 JS 精度丢失"""

    def render(self, content: Any) -> bytes:
        content = _convert_large_ints(content)
        return super().render(content)


# 全局配置
app_config: dict = {}


def load_config() -> dict:
    """加载 config.yaml 配置文件"""
    config_path = Path(__file__).parent.parent / "config.yaml"
    if config_path.exists():
        with open(config_path, "r", encoding="utf-8") as f:
            config = yaml.safe_load(f)
            logger.info(f"Loaded config from {config_path}")
            return config or {}
    logger.warning(f"config.yaml not found at {config_path}")
    return {}


async def _auto_migrate():
    """启动时自动添加缺失的列"""
    from sqlalchemy import text, inspect as sa_inspect
    from app.database import engine

    try:
        async with engine.connect() as conn:
            async with conn.begin():
                # 检查 roles 表是否有 max_tokens 列
                result = await conn.execute(text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'roles' AND column_name = 'max_tokens'"
                ))
                if not result.scalar():
                    await conn.execute(text("ALTER TABLE roles ADD COLUMN max_tokens INTEGER DEFAULT 8192"))
                    logger.info("Migration: added roles.max_tokens column")

                # 检查 companies 表是否有 token_stats 列
                result = await conn.execute(text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'companies' AND column_name = 'token_stats'"
                ))
                if not result.scalar():
                    await conn.execute(text("ALTER TABLE companies ADD COLUMN token_stats JSONB"))
                    logger.info("Migration: added companies.token_stats column")

                # 检查 companies 表是否有 profile_stats 列
                result = await conn.execute(text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'companies' AND column_name = 'profile_stats'"
                ))
                if not result.scalar():
                    await conn.execute(text("ALTER TABLE companies ADD COLUMN profile_stats JSONB"))
                    logger.info("Migration: added companies.profile_stats column")

                # 检查 tasks 表是否有 design_refs 列
                result = await conn.execute(text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'tasks' AND column_name = 'design_refs'"
                ))
                if not result.scalar():
                    await conn.execute(text("ALTER TABLE tasks ADD COLUMN design_refs TEXT"))
                    logger.info("Migration: added tasks.design_refs column")

                # 新增：execution_report (JSON), error_type (VARCHAR), quality_score (JSON)
                for col_name, col_type in [
                    ("execution_report", "JSON"),
                    ("error_type", "VARCHAR(50)"),
                    ("quality_score", "JSON"),
                    ("task_type", "VARCHAR(20) DEFAULT 'business'"),
                    ("open_findings", "JSON"),
                    ("lint_issues", "JSONB"),
                ]:
                    result = await conn.execute(text(
                        f"SELECT column_name FROM information_schema.columns "
                        f"WHERE table_name = 'tasks' AND column_name = '{col_name}'"
                    ))
                    if not result.scalar():
                        await conn.execute(text(f"ALTER TABLE tasks ADD COLUMN {col_name} {col_type}"))
                        logger.info(f"Migration: added tasks.{col_name} column")

                # 新增：companies.project_review (JSONB)
                result = await conn.execute(text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'companies' AND column_name = 'project_review'"
                ))
                if not result.scalar():
                    await conn.execute(text("ALTER TABLE companies ADD COLUMN project_review JSONB"))
                    logger.info("Migration: added companies.project_review column")

                # Migration: companies.role_requirements
                result = await conn.execute(text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'companies' AND column_name = 'role_requirements'"
                ))
                if not result.scalar():
                    await conn.execute(text("ALTER TABLE companies ADD COLUMN role_requirements JSONB"))
                    logger.info("Migration: added companies.role_requirements column")

                # 新增：documents 表
                result = await conn.execute(text(
                    "SELECT table_name FROM information_schema.tables WHERE table_name = 'documents'"
                ))
                if not result.scalar():
                    await conn.execute(text("""
                        CREATE TABLE documents (
                            id BIGINT PRIMARY KEY,
                            company_id BIGINT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
                            filename VARCHAR(500) NOT NULL,
                            original_name VARCHAR(500) NOT NULL,
                            content_type VARCHAR(100) NOT NULL,
                            size_bytes BIGINT NOT NULL,
                            file_path VARCHAR(1000) NOT NULL,
                            category VARCHAR(50) DEFAULT 'reference',
                            description TEXT,
                            version INTEGER DEFAULT 1,
                            created_at TIMESTAMP DEFAULT NOW()
                        )
                    """))
                    logger.info("Migration: created documents table")

                # 添加 tasks 表 (company_id, name) 唯一约束
                result = await conn.execute(text(
                    "SELECT constraint_name FROM information_schema.table_constraints "
                    "WHERE table_name = 'tasks' AND constraint_type = 'UNIQUE' "
                    "AND constraint_name = 'uq_tasks_company_name'"
                ))
                if not result.scalar():
                    try:
                        await conn.execute(text(
                            "ALTER TABLE tasks ADD CONSTRAINT uq_tasks_company_name UNIQUE (company_id, name)"
                        ))
                        logger.info("Migration: added unique constraint uq_tasks_company_name")
                    except Exception as e:
                        logger.warning(f"Migration: 无法添加 tasks 唯一约束（可能存在重复数据）: {e}")

                # Migration: 修复 parent_task_id 外键约束（添加 ON DELETE CASCADE）
                result = await conn.execute(text("""
                    SELECT 1 FROM information_schema.table_constraints
                    WHERE constraint_name = 'tasks_parent_task_id_fkey'
                    AND table_name = 'tasks'
                """))
                if result.scalar():
                    try:
                        await conn.execute(text(
                            "ALTER TABLE tasks DROP CONSTRAINT tasks_parent_task_id_fkey"
                        ))
                        await conn.execute(text(
                            "ALTER TABLE tasks ADD CONSTRAINT tasks_parent_task_id_fkey "
                            "FOREIGN KEY (parent_task_id) REFERENCES tasks(id) ON DELETE CASCADE"
                        ))
                        logger.info("Migration: fixed parent_task_id FK to ON DELETE CASCADE")
                    except Exception as e:
                        logger.warning(f"Migration: parent_task_id FK fix failed: {e}")
            # conn.begin() 的 __aexit__ 自动 commit
    except Exception as e:
        logger.warning(f"Auto migration skipped: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: 关闭 uvicorn access 日志（前端高频轮询 /tasks /workflow /agents）
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    # Startup
    global app_config
    app_config = load_config()

    # 注册所有工具
    from app.core.tools import register_all_tools
    register_all_tools()

    # 自动迁移
    await _auto_migrate()

    # 从 .md 文件同步角色定义到 roles 表
    try:
        from app.database import async_session
        from app.services.role_loader import sync_roles_from_files
        async with async_session() as db:
            await sync_roles_from_files(db)
    except Exception as e:
        logger.warning(f"角色同步失败（不影响启动）: {e}")

    logger.info("Application startup complete")
    yield
    # Shutdown
    logger.info("Application shutdown")


app = FastAPI(
    title="AI Company",
    description="AI智能工作室 - 多Agent协同平台",
    version="0.1.0",
    lifespan=lifespan,
    default_response_class=SafeIntJSONResponse,
)


@app.exception_handler(Exception)
async def global_exception_handler(request, exc):
    logger.exception("Unhandled exception")
    return SafeIntJSONResponse(
        status_code=500,
        content={"detail": str(exc), "type": type(exc).__name__},
    )

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register routers
app.include_router(companies.router)
app.include_router(roles.router)
app.include_router(agents.router)
app.include_router(tasks.router)
app.include_router(workflow.router)
app.include_router(logs.router)


@app.get("/")
async def root():
    return {"name": "AI Company API", "version": "0.1.0"}


@app.post("/api/filesystem/pick-directory")
async def pick_directory(body: dict | None = None):
    """打开系统原生目录选择对话框，返回用户选择的路径"""
    import asyncio
    from pydantic import BaseModel

    class PickDirBody(BaseModel):
        screen_x: int = 0
        screen_y: int = 0
        width: int = 800
        height: int = 600

    if body is None:
        body = {}
    req = PickDirBody(**body)

    def _open_dialog():
        try:
            import ctypes
            from ctypes import wintypes, windll, WINFUNCTYPE

            BIF_RETURNONLYFSDIRS = 0x0001
            BIF_NEWDIALOGSTYLE = 0x0040
            BFFM_INITIALIZED = 1
            SWP_NOSIZE = 0x0001
            SWP_NOZORDER = 0x0004

            class BROWSEINFO(ctypes.Structure):
                _fields_ = [
                    ("hwndOwner", wintypes.HWND),
                    ("pidlRoot", ctypes.c_void_p),
                    ("pszDisplayName", ctypes.c_wchar_p),
                    ("lpszTitle", ctypes.c_wchar_p),
                    ("ulFlags", wintypes.UINT),
                    ("lpfn", ctypes.c_void_p),
                    ("lParam", ctypes.c_long),
                    ("iImage", ctypes.c_int),
                ]

            # 对话框初始化回调：将对话框居中到浏览器窗口
            @WINFUNCTYPE(ctypes.c_int, wintypes.HWND, wintypes.UINT,
                         ctypes.c_long, ctypes.c_long)
            def browse_callback(hwnd, msg, lParam, lpData):
                if msg == BFFM_INITIALIZED:
                    # lpData 传递的是 (center_x, center_y)
                    cx, cy = lParam & 0xFFFF, (lParam >> 16) & 0xFFFF
                    dlg_w, dlg_h = 500, 400
                    x = max(0, cx - dlg_w // 2)
                    y = max(0, cy - dlg_h // 2)
                    windll.user32.SetWindowPosW(hwnd, None, x, y, 0, 0,
                                                SWP_NOSIZE | SWP_NOZORDER)
                return 0

            CoInitialize = windll.ole32.CoInitialize
            CoTaskMemFree = windll.ole32.CoTaskMemFree
            SHBrowseForFolderW = windll.shell32.SHBrowseForFolderW
            SHGetPathFromIDListW = windll.shell32.SHGetPathFromIDListW

            CoInitialize(None)

            # 将浏览器窗口中心坐标编码到 lParam (lo=x, hi=y)
            center_x = req.screen_x + req.width // 2
            center_y = req.screen_y + req.height // 2
            lparam = (center_y << 16) | (center_x & 0xFFFF)

            bi = BROWSEINFO()
            bi.hwndOwner = None
            bi.lpszTitle = "选择工作目录"
            bi.ulFlags = BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE
            bi.lpfn = ctypes.cast(browse_callback, ctypes.c_void_p)
            bi.lParam = lparam

            pidl = SHBrowseForFolderW(ctypes.byref(bi))
            if not pidl:
                return ""

            path_buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
            result = SHGetPathFromIDListW(pidl, path_buf)
            CoTaskMemFree(pidl)

            if result:
                return path_buf.value
            return ""
        except Exception as e:
            return f"__error__:{e}"

    result = await asyncio.to_thread(_open_dialog)

    if isinstance(result, str) and result.startswith("__error__:"):
        return {"path": "", "error": result[len("__error__:"):]}
    if not result:
        return {"path": "", "error": ""}

    return {"path": result, "error": ""}


@app.get("/api/tools/categories")
async def list_tool_categories():
    """列出所有可用的工具类别"""
    from app.core.tools import list_tool_categories, get_all_tools
    categories = list_tool_categories()
    all_tools = get_all_tools()
    return {
        "categories": categories,
        "tools": {cat: [t.name for t in tools] for cat, tools in all_tools.items()},
    }


@app.websocket("/ws/companies/{company_id}")
async def websocket_endpoint(websocket: WebSocket, company_id: str):
    await manager.connect(websocket, company_id)
    try:
        while True:
            data = await websocket.receive_text()
            # Client can send review decisions or task cancellations
            try:
                msg = json.loads(data)
                event = msg.get("event")
                if event == "review:submit":
                    # Forward to workflow service (Phase 6+ integration)
                    pass
                elif event == "task:cancel":
                    pass
            except json.JSONDecodeError:
                pass
    except WebSocketDisconnect:
        manager.disconnect(websocket, company_id)
