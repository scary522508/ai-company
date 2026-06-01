"""Planner 节点 - 需求分析 + PRD（一次 Claude Code 调用）"""
import json
import logging
from datetime import datetime

from app.core.claude_runner import run_claude_task
from app.core.state import CompanyState

logger = logging.getLogger(__name__)


async def planner_node(state: CompanyState) -> CompanyState:
    """使用 Claude Code 分析需求，同时输出需求分析报告和详细 PRD。"""
    requirement = state["requirement"]
    workdir = state.get("workdir", "")

    logger.info(f"[PLANNER] 开始需求分析 (workdir={workdir})")

    prompt = f"""请分析以下项目需求，直接输出需求分析报告和详细的产品需求文档（PRD）。

重要：不要调用任何工具（Read/Glob/Grep等），直接输出文本内容。

需求：{requirement}

请输出以下内容（每节都要充分展开）：

## 需求分析报告

### 1. 项目背景与目标
项目起因、解决什么问题、目标用户、商业价值与成功指标

### 2. 用户画像与使用场景
用表格列出每个用户角色（角色名称、典型特征、核心诉求、痛点），每个角色附 2-3 个 User Story

### 3. 功能模块拆解
列出所有功能模块，每个模块下列出具体功能点，标注优先级和业务价值，包含异常场景和边界条件

### 4. 优先级排序（MoSCoW）
P0/P1/P2/P3 每级列出具体功能并说明理由

### 5. 非功能性需求（每项至少 5 行实质性内容）
- **安全性**：认证方案（至少 API Key 或 JWT，可选认证按 PRD 需求）、限流策略（每用户/每 IP）、输入校验（Pydantic model 验证所有 API 参数）、密钥管理（环境变量/.env，不硬编码）、CORS 策略（仅允许配置的 origin）
- **可测试性**：测试框架选择（后端 pytest + httpx，前端 Vitest + Testing Library）、覆盖率目标（≥80%）、测试类型（单元测试 70% / 集成测试 20% / E2E 10%）、mock 策略、测试数据管理
- **可观测性**：日志方案（structlog 或 JSON 格式结构化日志）、健康检查端点（/health）、错误追踪与分级
- **部署**：Docker 镜像构建、环境变量管理（.env.example）、数据库迁移策略（Alembic）
- **工程规范**：代码格式化（ruff/black）、pre-commit 钩子（ruff + ruff-format）、Makefile 标准命令（dev/test/lint/migrate）、CI/CD 流水线（lint → test → build）

## 产品需求文档（PRD）

### 6. 业务规则定义
对每个核心功能逐一定义：触发条件、前置条件、业务逻辑（正常流+异常流）、后置结果、权限要求、数据约束

### 7. 页面交互说明
对每个页面逐一描述：入口路径、页面区域划分、表单字段与校验规则、列表列定义与分页方式、筛选排序、批量操作、按钮位置与确认提示、跳转逻辑、空/加载/错误状态

### 8. 业务流程说明
核心业务流程的逐步文字描述，包含分支和异常处理

### 9. 数据展示与追踪需求
各页面数据指标、统计需求

### 10. 边界条件与异常场景
空数据、极端输入、并发操作、大数据量等场景的处理要求

### 11. 验收标准
每个功能模块的正常场景和异常场景的可测试验收条件

注意：
- 聚焦于"做什么"和"为什么做"，不要定义 API 接口、数据库表结构等技术实现细节
- 如果用户明确说"不需要用户系统"等排除项，必须在报告中标注
- PRD 是架构师设计技术方案和测试工程师编写测试用例的直接依据，请务必详尽具体
- 每个小节至少写出 5 行实质内容
- 直接输出 Markdown 文本，不要尝试读写任何文件"""

    result = await run_claude_task(
        prompt, workdir if workdir else ".",
        task_name="需求分析+PRD",
        max_turns=5,
        tools="",
        max_budget_usd=2.0,
        timeout=7200,
    )

    full_text = result["result"].strip()

    if result.get("is_error", False) or len(full_text) < 100:
        logger.error(f"[PLANNER] 调用失败: {full_text[:200]}")
        full_text = f"（需求分析因执行问题未能完成，请重试。错误: {full_text[:200]}）"

    logger.info(f"[PLANNER] 完成，总长度: {len(full_text)} 字符, 耗费 ${result.get('cost_usd', 0):.4f}")

    # 将全文同时作为 analysis_report 和 product_doc
    # 下游 decomposer 需要 product_doc 来生成设计文档
    state["analysis_report"] = full_text
    state["product_doc"] = full_text

    state["stage"] = "awaiting_review"
    state["updated_at"] = datetime.now().isoformat()
    return state
