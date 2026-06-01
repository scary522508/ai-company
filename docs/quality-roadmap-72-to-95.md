# AI Company Output Quality: 72 → 95 分超越路线图

## Context

DeepSeek 对 ai-company 生成的测试73项目评分 72/100，与巨头平台（90分）差距主要集中在：
- **安全性 (32/100)** — 无认证、无限速、密钥明文
- **可测试性 (15/100)** — 零测试文件
- **运维/基础设施 (55/100)** — 无 CI/CD、无结构化日志、无 Alembic 迁移
- **可复现性 (70/100)** — 无 Makefile、无 pre-commit

**核心洞察**：不要在"代码生成质量"上超越巨头，而在"从需求到部署的完整闭环体验"上超越。改的是 ai-company 的流水线节点（planner → decomposer → executor → checker），让生成的项目**自动包含**安全、测试、基础设施。

---

## 阶段一：流水线质量注入（72→85 分）— 改 4 个节点 ✅ 已完成 (2026-04-14)

### 1.1 Planner 节点：增强非功能需求提取 ✅

**文件：** `backend/app/core/nodes/planner.py` (lines 19-69)

**改动：** 在 planner prompt 的"非功能需求"部分，增加强制要求的子项：

```
5. 非功能性需求（每项至少 5 行实质性内容）：
   - 安全性：认证方案（至少 API Key 或 JWT）、限流策略、输入校验、密钥管理
   - 可测试性：测试框架选择、覆盖率目标（≥80%）、测试类型（单元/集成/E2E）
   - 可观测性：日志方案（structlog/JSON 格式）、健康检查端点、错误追踪
   - 部署：Docker 镜像构建、环境变量管理、数据库迁移策略（Alembic）
   - 工程规范：代码格式化（ruff/black）、pre-commit 钩子、Makefile 命令
```

**目的：** 让 PRD 文档中明确包含安全、测试、运维要求，后续节点以此为依据。

### 1.2 Decomposer 节点：注入安全/测试/基建任务 ✅

**文件：** `backend/app/core/nodes/decomposer.py`

**改动 A：增强基建脚手架注入** (function `_inject_scaffolding_tasks()`, line 864)

在现有 6 个基建任务之后，追加：

```python
# 7. 安全基础设施
{"name": "[基建] 安全基础设施与中间件", "role_key": "backend_senior",
 "description": "添加 API Key 认证中间件（可选，按 PRD 需求）、CORS 配置、输入校验、密钥脱敏。创建 security/ 目录",
 "depends_on": ["[基建] 后端核心骨架"], ...}

# 8. 测试基础设施
{"name": "[基建] 测试基础设施与配置", "role_key": "backend_dev",
 "description": "配置 pytest + pytest-asyncio + httpx 测试框架，创建 conftest.py（内存 SQLite fixture）、tests/ 目录结构、覆盖率配置（pytest-cov）",
 "depends_on": ["[基建] 后端核心骨架"], ...}
```

**改动 B：让 dev 任务自动生成配套测试**

修改任务分解 prompt (line 1397-1443)，在 `<task_rules>` 中增加：

```
- 每个 backend_dev/frontend_dev 业务任务必须在其 description 中要求：创建对应的单元测试文件
- 测试文件路径约定：后端 tests/test_xxx.py，前端 src/__tests__/xxx.test.ts
- 测试内容应覆盖：正常流程、边界条件、错误处理（至少 3 个测试用例）
```

**改动 C：增强 devops 任务注入** (function `_inject_docs_task()`, line 1031)

将现有 `[运维] 项目启动文档` 任务扩展为更完整的基建任务：

```python
{"name": "[运维] 工程化基建与部署配置", "role_key": "devops_writer",
 "description": """
 1. 创建 Makefile：make dev / make test / make lint / make docker-build / make migrate
 2. 配置 Alembic：生成初始迁移脚本，配置 env.py 读取数据库 URL
 3. 创建 .pre-commit-config.yaml（ruff/black）、.github/workflows/ci.yml（lint + test + build）
 4. 创建 .env.example，确保无真实密钥
 5. 确保 structlog 实际被使用（替换 logging.getLogger）
 """}
```

**改动 D：在系统设计 prompt 中强化安全/测试部分** (lines 1320-1343)

在输出要求中增加：
```
- 安全设计：认证流程、限流方案、密钥管理、输入校验策略、CORS 策略
- 测试策略：测试金字塔（单元 70% / 集成 20% / E2E 10%）、mock 策略、覆盖率目标
```

### 1.3 Executor 节点：强制测试和安全约束 ✅

**文件：** `backend/app/core/nodes/executor.py`

**改动 A：增强自测要求** (lines 398-406)

现有自测要求只检查语法和启动。扩展为：

```python
_SELF_TEST_REQUIREMENT = """【自测要求】
- 确保代码无语法错误
- 如果是后端 API：
  - 创建对应的测试文件 tests/test_xxx.py，至少 3 个测试用例
  - 测试应覆盖：正常流程、参数校验（无效输入返回 400）、边界条件
  - 运行 pytest 并在输出中报告测试结果
- 如果是前端页面：
  - 创建对应的测试文件 src/__tests__/xxx.test.ts(x)
  - 确保构建无报错（npm run build 或 vite build）
"""
```

**改动 B：对 backend_senior 基建任务增加安全模板**

在 executor 的上下文构建中（lines 325-396），当 task_name 包含"安全"时，追加安全模板提示：

```
【安全模板参考】
- API Key 认证：依赖注入方式（Depends(get_current_user)），可选认证（PRD 不要求时可跳过）
- CORS：仅允许配置的 origin，不要用 "*"
- 输入校验：所有 API 参数使用 Pydantic model 验证
- 密钥脱敏：日志和 API 响应中 API Key 显示为 sk-***...***
```

### 1.4 Checker 节点：新增安全和测试检查规则 ✅

**文件：** `backend/app/core/nodes/checker.py`

**改动 A：新增程序化检查** (function `run_programmatic_checks()`, line 1081)

在现有 15 个检查之后追加：

```python
# 16. _check_security_basics() — 后端基建完成后检查安全中间件
#    检查 middleware/ 目录存在，CORS 不是 allow_origins=["*"]

# 17. _check_test_infrastructure() — 测试基建任务完成后检查
#    conftest.py 存在、pytest 配置在 pyproject.toml 中

# 18. _check_test_coverage_per_task() — dev 任务完成后检查对应测试文件
#    如果任务创建了 backend/ 文件，tests/ 下应有对应 test_*.py
#    如果任务创建了 frontend/ 文件，src/__tests__/ 下应有对应 test 文件

# 19. _check_makefile_exists() — devops 任务完成后检查 Makefile 存在且包含标准 target

# 20. _check_alembic_configured() — 检查 alembic.ini 和 alembic/versions/ 目录存在

# 21. _check_structured_logging() — 检查是否使用了 structlog（或至少 logging 配置了 JSON 格式）
```

**改动 B：调整评分权重**

在 LLM review prompt (`claude_runner.py` line 1260-1282) 中调整评分维度，增加 `testability` 和 `security` 权重：

```
SCORE: correct=N code_quality=N security=N testability=N maintainability=N performance=N
```

将 score guidance 从 "70-85 正常范围" 改为 "80-90 正常范围"。

**改动 C：测试文件存在性检查增强** (现有 `_check_test_file_existence()`, line 890)

现有检查是 warning 级别。对 `backend_dev`/`frontend_dev` 角色的业务任务，如果创建了业务文件但无配套测试文件，提升为 `warning`（不是 critical，避免阻塞首次实现），但在 feedback 中明确指出需要补充测试。

---

## 阶段二：ai-company 自身工程化（85→90 分）

### 2.1 Docker 化 ai-company

**新建文件：**
- `Dockerfile` — 多阶段构建（backend + frontend）
- `docker/docker-compose.yaml` — 更新，增加 backend + frontend 服务

**改动文件：**
- `backend/app/main.py` — 确保 lifespan 不依赖交互式输入
- `start.sh` → 新增 `docker-compose up` 一键启动

### 2.2 结构化日志

**文件：** `backend/app/main.py` (lines 15-34)

替换 `logging.basicConfig` 为 `structlog`：
```python
import structlog
structlog.configure(processors=[structlog.processors.JSONRenderer()])
logger = structlog.get_logger()
```

### 2.3 Alembic 迁移

**新建文件：**
- `alembic.ini`
- `backend/alembic/env.py`
- `backend/alembic/versions/001_initial.py`

**改动文件：** 删除 `main.py` 中的 `_auto_migrate()` 函数，改用 Alembic。

### 2.4 Makefile

**新建文件：** `Makefile`
```makefile
dev:        # 启动所有服务
test:       # pytest --cov
lint:       # ruff check + format
docker-build:  # Docker 镜像构建
migrate:    # alembic upgrade head
```

### 2.5 测试覆盖率

**改动文件：** `backend/pyproject.toml`
- 添加 `pytest-cov` 依赖
- 添加 `[tool.pytest.ini_options]` 配置 `--cov` 默认参数
- 添加 `[tool.coverage.run]` / `[tool.coverage.report]` 配置，最低 80% 门禁

### 2.6 Pre-commit Hooks

**新建文件：** `.pre-commit-config.yaml`
```yaml
repos:
  - repo: https://github.com/astral-sh/ruff-pre-commit
    hooks: [ruff, ruff-format]
```

### 2.7 CI/CD Pipeline

**新建文件：** `.github/workflows/ci.yml`
- lint → test → coverage check → build Docker image
- PR 触发，main 分支推送触发

---

## 阶段三：超越巨头的能力（90→95 分）

### 3.1 质量评分仪表盘

**改动文件：** `backend/app/core/nodes/checker.py`

在 checker 的 LLM review 中，收集每个任务的 6 维度分数（correct, code_quality, security, testability, maintainability, performance）。在项目完成后，汇总为项目质量报告 `docs/quality_report.md`：

```markdown
# 项目质量报告
## 总分：85/100
## 维度得分
| 维度 | 得分 | 说明 |
|------|------|------|
| 安全性 | 78 | 缺少 API Key 轮换机制 |
| 可测试性 | 82 | 覆盖率 85%，缺少 E2E 测试 |
...
## 改进建议
1. 增加 JWT 认证
2. 补充边界条件测试
```

### 3.2 基于状态机的测试用例自动生成

**改动文件：** `backend/app/core/nodes/decomposer.py` (integration test injection)

利用 `docs/design/state-machine.md` 中定义的状态机和 API 清单，自动生成更精确的集成测试任务描述：

```python
def _generate_integration_test_description(state_machine_doc, api_list_doc):
    """读取状态机定义和 API 清单，生成覆盖所有状态转换的集成测试描述"""
    states = extract_states(state_machine_doc)
    transitions = extract_transitions(state_machine_doc)
    apis = extract_apis(api_list_doc)
    return f"基于以下状态转换生成测试：{transitions}\n覆盖以下 API：{apis}"
```

### 3.3 自修复机制

**改动文件：** `backend/app/core/nodes/executor.py`, `backend/app/core/graph.py`

当 executor 执行失败（空输出、超时、模型错误）时：
1. 自动分析失败原因（已有 feedback 机制）
2. 如果是依赖问题（上游任务未产出预期文件），自动标记依赖任务需要重做
3. 如果是模型问题，自动降级到备用模型重试

### 3.4 安全扫描集成

**改动文件：** `backend/app/core/nodes/checker.py`

在 checker 的 programmatic checks 中，增加对生成项目的安全扫描：
- 扫描 `.env` 文件是否包含真实密钥
- 检查 `requirements.txt` / `pyproject.toml` 中是否有已知漏洞依赖（通过 safety 或 pip-audit）
- 检查 CORS 配置是否过于宽松
- 检查是否有 SQL 注入风险（字符串拼接的 SQL）

---

## 实现优先级与依赖关系

```
阶段一（核心 — 改 4 个节点文件）✅ 已完成
  ├─ 1.1 Planner prompt 增强（无依赖）✅
  ├─ 1.2 Decomposer 任务注入（依赖 1.1，确保 PRD 有安全/测试需求）✅
  │     ├─ A. 基建任务追加 ✅
  │     ├─ B. dev 任务要求配套测试 ✅
  │     ├─ C. devops 任务扩展 ✅
  │     └─ D. 设计文档安全/测试部分 ✅
  ├─ 1.3 Executor 执行约束（依赖 1.2）✅
  │     ├─ A. 自测要求扩展 ✅
  │     └─ B. 安全模板提示 ✅
  └─ 1.4 Checker 检查规则（依赖 1.2 和 1.3）✅
        ├─ A. 新增 5 个程序化检查 ✅ (security_basics, test_infrastructure, makefile, alembic, structured_logging)
        ├─ B. 评分维度调整 + testability ✅
        └─ C. 测试文件检查增强 ✅

附加项 ✅
  ├─ 13.4 LLM 审查增强（max_turns=2, budget 1.0, 截断 800 行）✅
  └─ 13.6.4 前端测试要求（frontend_dev.md + decomposer task_rules）✅

阶段二（ai-company 自身工程化 — 无依赖，可与阶段一并行）
  ├─ 2.1 Docker 化
  ├─ 2.2 结构化日志
  ├─ 2.3 Alembic 迁移
  ├─ 2.4 Makefile
  ├─ 2.5 测试覆盖率配置
  ├─ 2.6 Pre-commit Hooks
  └─ 2.7 CI/CD Pipeline

阶段三（高级能力 — 依赖阶段一完成）
  ├─ 3.1 质量评分仪表盘
  ├─ 3.2 状态机驱动测试生成
  ├─ 3.3 自修复机制
  └─ 3.4 安全扫描集成
```

---

## 验证方法

### 阶段一验证
1. 用 ai-company 重新生成一个项目（类似测试73的规模）
2. 检查生成的项目是否包含：
   - `[基建] 安全基础设施` 和 `[基建] 测试基础设施` 任务
   - 每个 dev 任务是否创建了配套测试文件
   - 是否有 Makefile、.pre-commit-config.yaml、alembic 配置
   - 是否使用了 structlog 而非 logging.getLogger
3. 运行生成项目的 `make test` 确认测试通过
4. 用同样的评分标准重新打分，目标 85+

### 阶段二验证
1. `cd backend && python -m pytest tests/ -v --cov=app --cov-report=term-missing`
2. `make docker-build` 构建成功
3. `make lint` 通过
4. CI/CD pipeline 在 GitHub Actions 上运行成功

### 阶段三验证
1. 生成项目后检查 `docs/quality_report.md` 是否生成
2. 集成测试是否覆盖状态机定义的所有转换
3. 失败任务是否自动重试成功
4. 安全扫描是否检出故意植入的漏洞

---

## 关键文件清单

| 文件 | 阶段 | 改动类型 | 状态 |
|------|------|---------|------|
| `backend/app/core/nodes/planner.py` | 1.1 | 修改 prompt | ✅ |
| `backend/app/core/nodes/decomposer.py` | 1.2 | 修改 4 处 | ✅ |
| `backend/app/core/nodes/executor.py` | 1.3 | 修改 2 处 | ✅ |
| `backend/app/core/nodes/checker.py` | 1.4 | 新增 5 个检查函数 | ✅ |
| `backend/app/core/claude_runner.py` | 1.4B | 修改 review prompt | ✅ |
| `backend/roles/development/frontend_dev.md` | 13.6.4 | 添加测试要求 | ✅ |
| `backend/app/main.py` | 2.2, 2.3 | 重构日志和迁移 | 待做 |
| `backend/pyproject.toml` | 2.5 | 添加依赖和配置 | 待做 |
| `Makefile` | 2.4 | 新建 | 待做 |
| `.pre-commit-config.yaml` | 2.6 | 新建 | 待做 |
| `.github/workflows/ci.yml` | 2.7 | 新建 | 待做 |
| `Dockerfile` | 2.1 | 新建 | 待做 |
| `alembic.ini` + `backend/alembic/` | 2.3 | 新建 | 待做 |
