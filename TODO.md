# TODO — 待开发功能

## ~~已完成功能归档~~

> 以下功能已实现，不再列出详细条目：
> - 6. 工作流节点耗时统计（实时 WS 推送、持久化、前端面板）
> - 7. Token 消耗统计与效率优化（任务/角色级 token 统计）
> - 8. Checker 优化（`_just_executed_tasks` 只审查本轮新增完成的任务）
> - 9. 运维文档编写角色（README/INSTALL/RUN/DEPLOY 文档）
> - 10. LLM 模型自选/混用（角色级 provider/model/api_key 可覆盖全局配置）
> - 11. 任务执行日志可视化（工具调用持久化、前端任务详情弹窗）
> - 12. 详细需求文档（数据实体、状态流转、接口契约、验收标准）
> - 3. 架构师职责扩展（DESIGN.md + docs/design/*.md 设计文档）
> - 2.3 项目脚手架初始化（基建任务注入、验证、设计文档对齐）

---

## 13. 角色定义标准化与质量提升

### 13.1 角色定义标准化（P0）

**已实现**：
- 角色标准格式文档 + 10 个角色 .md 文件（`backend/roles/`）
- 角色加载服务（`role_loader.py`，启动时 INSERT，API 支持强制同步）
- 角色定义去技术栈硬编码（改为引用设计文档）

**待实现**：
- [ ] 前端角色编辑页面支持按标准格式的 7 个维度编辑

### 13.2 角色拆分与新增（P1）

**已实现**：
- `test_writer` 和 `code_reviewer` 角色文件和种子数据
- decomposer prompt 增加 test_writer 角色分配规则

**待实现**：
- [ ] 保留 `qa_engineer` 兼容旧项目，新项目默认使用 test_writer + code_reviewer

### ~~13.3 Checker 与测试角色的闭环（P1）~~

已全部实现：
- decomposer 在开发任务之后自动插入 test_writer 任务
- Checker 测试文件存在性检查
- Checker 解析 test_writer 执行结果（通过/失败统计）
- 测试失败时自动创建 bug_fix 子任务

### 13.4 Checker 质量提升（P2）

**已实现**：
- `_check_lint_evidence`：检查开发任务是否执行了 lint
- `_check_secrets_leak`：扫描硬编码 API Key、密码、Token
- `_check_todo_residual`：扫描残留的 TODO/FIXME/HACK 标记
- LLM 审查触发条件已改善：从 `result_len > 200` 改为 `len(written_files) <= 1 and not has_warnings`
- `tasks.lint_issues` DB 字段（JSONB，存储 lint 结构化结果）

**待实现**：
- [ ] LLM 审查分层策略：根据任务复杂度（简单/中等/复杂）动态调整审查力度
  - 简单（单文件 <200 行）：只用程序化检查，跳过 LLM
  - 中等（2-5 文件）：LLM 审查 max_turns=1, budget=$0.3
  - 复杂（>5 文件或有依赖任务）：LLM 审查 max_turns=2, budget=$0.5，允许 grep 搜索

### ~~13.6.1 Checker 新增程序化检查维度（P1）~~

已全部实现：
- `_check_secrets_leak`：7 种敏感信息正则（sk-、AKIA、password=、PEM 私钥等），排除模板文件，标记为 critical
- `_check_todo_residual`：按语言分组的 TODO/FIXME/HACK 匹配，排除测试文件，标记为 warning
- 编译/类型检查：通过 `_check_lint_evidence` 检查 executor 是否执行了 lint（ruff/tsc 等）

### 13.6.2 LLM 审查策略优化（P2）

**已实现**：
- 删除 `result_len > 200` 跳过条件（已改为文件数 + warning 条件）

**待实现**：
- [ ] 新增分层审查策略（见 13.4）
- [ ] 有 warning 或文件数 > 5 时放宽触发（而非几乎全部跳过）

### ~~13.6.3 多模型协作（P3）~~

> 当前无实际影响：GLM Coding Plan 所有模型指向 glm-5-turbo，无模型差异化。等未来接入真正的 Anthropic API 时再实施。

### ~~13.6.4 前端测试要求（P2）~~

已实现：
- `frontend_dev.md` 新增测试职责（Vitest + React Testing Library，至少 3 个用例）
- decomposer task_rules 要求每个 frontend_dev 任务创建配套测试文件（`src/__tests__/xxx.test.tsx`）
- 测试文件必须列入 `target_files`

### 13.6.5 项目级审查（P3）

当前 checker 逐任务审查，缺乏全局视角：
- 检查跨任务文件一致性（任务 A 的模块与任务 B 的 import 是否匹配）
- 检查整体架构是否符合 design 文档
- 检查是否有遗漏的功能点（对比需求文档 vs 实际产出）
- 可作为 workflow 最终节点（所有任务 done 之后、completed 之前）

### 13.6.6 Checker 自动生成最小复现测试（P3）

当 checker 发现代码问题时，自动生成最小失败测试用例作为 bug_fix 上下文：
- checker 发现问题 → 生成 `test_<issue>.py`（断言预期行为）
- 将测试文件作为 bug_fix 任务输入
- 积累的测试成为项目回归测试资产

### 13.7 模型选择链路统一（P3 — 当前无实际影响）

> 当前 settings.json 中 sonnet=opus=haiku=glm-5-turbo，所有模型选择实际无效。等未来支持真正的多模型协作时再实施。

**已实现**：
- executor.py：从 task 的 role_key 查角色模型，替换了硬编码 `"sonnet"`

**待实现**：
- [ ] planner.py：从 product_manager 角色查模型，传 `--model`
- [ ] decomposer.py：从 architect 角色查模型，传 `--model`
- [ ] checker.py（LLM 审查）：`config.yaml` 新增 `checker_review_model`，支持独立配置
- [ ] config.yaml 新增 `default_model` 字段作为全局兜底

### ~~13.6.7 静态分析 lint 输出结构化存储（P2）~~

已实现：`tasks.lint_issues` DB 字段 + `_check_lint_evidence` 程序化检查。

**待实现**：
- [ ] 前端任务详情弹窗展示 lint 问题列表（后端 API 已通过 `execution_report` 暴露）

### 13.6.8 代码覆盖率历史记录与趋势展示（P3）

- test_writer 执行 `pytest --cov --cov-report=json` 生成覆盖率数据
- 存入 `companies.coverage_history`（JSONB 数组），需新增 DB 列
- 前端 StatsBar 增加覆盖率趋势迷你图（sparkline）
- 覆盖率较上次下降 > 5% 时 WebSocket 推送 warning

### 13.6.9 任务级代码变更 Diff 可视化（P3）

- executor 任务完成后用 `git diff HEAD` 保存变更统计和完整 diff
- 存入 `tasks.code_diff`（TEXT 字段），需新增 DB 列
- 前端任务详情弹窗增加 "代码变更" Tab（变更统计 + 语法高亮 diff）

### 13.6.10 模型成本估算与预算告警（P3）

- 项目级设置预算上限（`companies.budget_limit`），需新增 DB 列
- 根据模型单价 + token 消耗实时估算累计成本
- 阈值告警：80% warning / 100% critical + 自动暂停新任务分发
- 前端 StatsBar 展示预算进度条 + 项目设置页配置入口

### ~~13.6.11 不采纳的建议及理由~~

| DeepSeek 建议 | 不采纳理由 |
|--------------|-----------|
| GPT-4o/5.4 做 Decomposer | 只能走 Claude Code CLI |
| tests_required / min_coverage 字段 | 过度工程化，decomposer prompt 约束即可 |
| 角色定义用 JSON 格式 | 已采用 Markdown（可读性更好） |
| QA 强制审查阶段 | 已用 test_writer + code_reviewer 替代 |
| 写脚本从 The Agency 导入角色 | 格式差异大，手动挑选更可靠 |

### 13.8 计费感知的角色策略系统（P2）

> 核心洞察：按 Prompt 计费 vs 按 Token 计费是最优策略完全相反的两种模式。

**方案**：在 config.yaml 中声明计费模式（`prompt` / `token`），各节点根据模式自动切换策略。

| 策略维度 | Prompt 模式（当前） | Token 模式 |
|---------|-------------------|-----------|
| decomposer 拆分粒度 | 尽量合并任务（减少调用次数） | 适当拆细（每次 context 小） |
| executor context | 多给文档 | 精简 context |
| executor max_turns | 尽量高 | 控制轮次 |
| checker LLM 审查 | 能跳就跳 | 该审就审 |
| 模型选择 | 全用同一个 | 简单用 Haiku，复杂用 Sonnet |
| 并发控制 | 保守 | 激进 |

**待实现**：
- [ ] config.yaml 新增 billing 配置块
- [ ] 各节点增加 billing mode 判断逻辑
- [ ] executor token 模式下 context 裁剪
- [ ] checker token 模式下放宽 LLM 审查触发条件
- [ ] 前端 StatsBar 展示当前计费模式和成本策略说明

---

## 2. 迭代功能（Bug 任务系统 + 变更影响分析）

### 2.1 任务执行分析能力（支撑 bug 迭代的核心基础设施）

**已实现**：
- 每任务执行报告（`tasks.execution_report`）
- 质量评分（`tasks.quality_score`）
- 错误分类（`tasks.error_type`）
- API 暴露（`_task_to_dict` 和 `list_tasks` 已包含上述字段）

**待实现**：
- [ ] **日志分析引擎**：自动检测异常模式（高频 file_read、file_edit 循环、search_files 全未命中）
- [ ] **效率评分系统**：单任务效率分 = f(迭代次数, 工具调用数, file_read 占比, 重试次数, 耗时)
- [ ] **跨版本对比**：版本间指标对比（耗时/质量/token 变化）、回归风险标注
- [ ] **工作流完成总结**：项目完成时自动生成总结报告（总耗时、成功率、效率排名、错误分布）

### 2.2 Bug 任务系统

**已实现**：
- checker 发现 warning 时自动创建 bug_fix 子任务
- `Task.task_type`（business/bug_fix）和 `Task.open_findings` 字段
- bug 任务注入 state 供 dispatcher 拾取执行
- 防重复 + 防无限循环（bug_fix 不再产生子 bug_fix）
- test_writer 部分失败 → 为原始 dev 任务创建 bug_fix
- 集成测试 Bug → 注入复测任务（bug_fix 完成后重新验证）

**待实现**：
- [ ] 测试工程师根据测试结果主动创建 bug 任务（当前仅 checker 自动创建）
- [ ] bug 任务与原有开发任务关联展示
- [ ] 支持迭代轮次管理（第1轮、第2轮...）
- [ ] **变更影响分析师角色**：分析改动范围，面向人类（业务语言）和测试工程师（技术范围）
- [ ] **需求增加/优化/Bug 修复入口**：对已有项目追加新需求或修复 bug
- [ ] **参考文档/业务规则上传**：用户上传 PRD、业务规则等作为 PM 输入素材

---

## 1. 智能角色决策（架构师分析 → HR 招聘）

当前问题：创建项目时需要手动预配所有角色，没有 API Key 的角色走模拟模式产出空壳。

目标：架构师根据系统设计文档自动决定需要哪些角色：
1. 架构师生成设计文档后，分析项目规模和技术需求
2. 输出所需角色清单（角色名、职责描述、技能要求、推荐模型配置）
3. 对比项目已有角色，识别缺失的角色
4. **HR 部门角色**介入：与架构师沟通确认各角色需求
5. HR 根据确认结果创建缺失的预设角色

## 4. UI 工程师角色

- 新增 UI 工程师角色
- 出具静态页面及页面跳转逻辑、显示内容
- 支持客户对 UI 结果反复沟通调整（多轮迭代）
- 与前端工程师协作：UI 定稿后交给前端实现

## 5. 角色分级系统（Plus 版 / 基础版）

同一角色支持多个级别（初级/高级），高级变体增加额外职责：
- 高级后端：维护接口文档（Swagger/OpenAPI）、字段详细说明
- 高级架构师：输出系统设计文档、字段变更管理
- 高级测试：变更影响分析、回归测试策略

## 产品文档优化

当前产品经理输出偏技术，应聚焦业务需求而非数据库/字段等技术细节。
- 技术定义（字段、接口）应由架构师负责
- 参考用户提供的 PRD 文档库优化 prompt

---

## 6. 赏金任务模式（二次开发分支）

> 当前项目（greenfield 从零建项目）稳定后，开分支进行二次开发，支持 GitHub/其他平台的赏金任务。

### 核心差异

| 维度 | 当前（Greenfield） | 赏金模式（Brownfield） |
|------|-------------------|----------------------|
| 输入 | 自由文本需求 | GitHub Issue URL / 平台任务描述 |
| 代码基础 | 空 workdir | clone 已有仓库 |
| 工作流 | 需求分析→架构设计→基建→开发 | 克隆→Issue解析→代码定位→修改→测试→PR |
| 输出 | 文件系统 | Git commit + PR |

### 需要新增的能力

**P0 — 核心流程**：
- Git 工具集：git_clone、git_branch、git_commit、git_push、git_create_pr
- Brownfield 工作流模式：跳过产品分析和基建阶段
- Issue 解析器：支持 GitHub Issue URL 拉取内容

**P1 — 代码理解**：
- 深度代码导航：增强 agent 对大型代码库的理解
- 代码依赖图谱：函数调用链和模块依赖关系
- 现有测试运行：专门的"运行已有测试套件"工作流步骤

**P2 — 质量保障**：
- 修改影响分析 + 回归测试策略
- PR 模板生成
- 冲突检测

**P3 — 平台集成**：
- 多平台支持（GitHub / GitLab / Gitee）
- 任务状态同步
- 自动接单/报价
