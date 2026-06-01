"""角色加载服务：从 .md 文件同步角色定义到 roles 表。

.md 文件是角色的「源」（Git 版本控制），roles 表是「运行时缓存」。
启动时仅 INSERT 新角色（ON CONFLICT DO NOTHING），不覆盖已有数据。
前端修改的运行配置（temperature、model_name 等）不会被重启覆盖。
"""
import logging
import re
from pathlib import Path

import yaml
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.models.company import Role

logger = logging.getLogger(__name__)

# .md 文件所在目录（backend/roles/）
ROLES_DIR = Path(__file__).resolve().parent.parent.parent / "roles"


def _parse_role_md(filepath: Path) -> dict | None:
    """解析角色 .md 文件，返回 dict。

    格式：
    ---
    role_key: xxx
    display_name: xxx
    ...（YAML frontmatter）
    ---
    ## 角色定位
    ...（Markdown body → system_prompt）
    """
    text = filepath.read_text(encoding="utf-8")

    # 提取 YAML frontmatter
    match = re.match(r'^---\s*\n(.*?)\n---\s*\n(.*)', text, re.DOTALL)
    if not match:
        logger.warning(f"角色文件 {filepath.name} 格式无效（缺少 YAML frontmatter）")
        return None

    try:
        meta = yaml.safe_load(match.group(1))
    except yaml.YAMLError as e:
        logger.warning(f"角色文件 {filepath.name} YAML 解析失败: {e}")
        return None

    if not meta or "role_key" not in meta:
        logger.warning(f"角色文件 {filepath.name} 缺少 role_key")
        return None

    system_prompt = match.group(2).strip()

    # 解析 tools：逗号分隔字符串 → 列表
    tools_raw = meta.get("tools", "")
    if isinstance(tools_raw, str):
        tools = [t.strip() for t in tools_raw.split(",") if t.strip()]
    elif isinstance(tools_raw, list):
        tools = tools_raw
    else:
        tools = []

    return {
        "role_key": meta["role_key"],
        "display_name": meta.get("display_name", meta["role_key"]),
        "system_prompt": system_prompt,
        "model_provider": meta.get("model_provider", "anthropic"),
        "model_name": meta.get("model_name", ""),
        "temperature": meta.get("temperature", 0.5),
        "max_instances": meta.get("max_instances", 3),
        "tools": tools,
        "is_preset": True,
        "tier": meta.get("tier", "standard"),
        "category": meta.get("category", ""),
    }


async def sync_roles_from_files(db, force: bool = False) -> int:
    """扫描 roles/ 目录下所有 .md 文件，同步角色到 roles 表。

    Args:
        force: True = UPSERT（覆盖已有数据），False = 仅 INSERT（跳过已有）

    Returns:
        同步的角色数量（新增或更新）
    """
    if not ROLES_DIR.is_dir():
        logger.warning(f"角色目录不存在: {ROLES_DIR}")
        return 0

    # 收集所有 .md 文件
    md_files = sorted(ROLES_DIR.rglob("*.md"))
    if not md_files:
        logger.warning(f"角色目录为空: {ROLES_DIR}")
        return 0

    synced = 0
    for filepath in md_files:
        data = _parse_role_md(filepath)
        if not data:
            continue

        role_key = data.pop("role_key")
        data.pop("tier", None)      # DB 无此字段
        data.pop("category", None)  # DB 无此字段

        try:
            stmt = pg_insert(Role).values(
                role_key=role_key,
                **data,
            )
            if force:
                # 强制同步：覆盖 system_prompt、display_name、tools、is_preset
                stmt = stmt.on_conflict_do_update(
                    index_elements=["role_key"],
                    set_={
                        "system_prompt": data["system_prompt"],
                        "display_name": data["display_name"],
                        "tools": data["tools"],
                        "is_preset": data["is_preset"],
                    },
                )
            else:
                stmt = stmt.on_conflict_do_nothing(index_elements=["role_key"])

            result = await db.execute(stmt)
            if result.rowcount and result.rowcount > 0:
                synced += 1
                logger.info(f"[ROLE_LOADER] {'更新' if force else '新增'}角色: {role_key}")
        except Exception as e:
            logger.error(f"同步角色 {role_key} 失败: {e}")

    if synced:
        await db.commit()
    logger.info(f"[ROLE_LOADER] {'强制同步' if force else '扫描'}了 {len(md_files)} 个角色文件，{synced} 个{'更新' if force else '新增'}")

    return synced
