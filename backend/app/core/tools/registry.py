"""
工具注册表 - 管理所有可用工具

工具按类别组织（如 file_tools, bash_tools, search_tools），
角色通过类别名引用工具集。
"""
import logging
from langchain_core.tools import BaseTool

logger = logging.getLogger(__name__)

# 全局工具注册表: category_name → [tool, ...]
TOOL_REGISTRY: dict[str, list[BaseTool]] = {}


def register_tools(category: str, tools: list[BaseTool]) -> None:
    """注册一组工具到指定类别"""
    if category in TOOL_REGISTRY:
        existing_names = {t.name for t in TOOL_REGISTRY[category]}
        for t in tools:
            if t.name in existing_names:
                logger.warning(f"Tool '{t.name}' already registered in category '{category}', skipping")
        new_tools = [t for t in tools if t.name not in existing_names]
        TOOL_REGISTRY[category].extend(new_tools)
    else:
        TOOL_REGISTRY[category] = list(tools)
    logger.debug(f"Registered {len(tools)} tools in category '{category}'")


def get_tools_by_categories(categories: list[str]) -> list[BaseTool]:
    """根据类别列表获取所有工具（去重）"""
    seen = set()
    result = []
    for cat in categories:
        for tool in TOOL_REGISTRY.get(cat, []):
            if tool.name not in seen:
                seen.add(tool.name)
                result.append(tool)
    return result


def get_all_tools() -> dict[str, list[BaseTool]]:
    """获取所有已注册工具（按类别分组）"""
    return dict(TOOL_REGISTRY)


def list_tool_categories() -> list[str]:
    """列出所有已注册的工具类别"""
    return list(TOOL_REGISTRY.keys())


def register_all_tools() -> None:
    """注册所有内置工具模块"""
    from app.core.tools import file_tools, bash_tools, search_tools

    # 注册内置工具
    file_tools.register()
    bash_tools.register()
    search_tools.register()

    logger.info(f"Registered {len(TOOL_REGISTRY)} tool categories: {list(TOOL_REGISTRY.keys())}")
