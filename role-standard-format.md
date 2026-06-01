# AI Company 角色定义标准格式

## 设计理念

角色定义是 AI Company 质量体系的基础。一个好的角色定义 = 清晰的边界 + 可验证的产出 + 明确的失败模式。

参考了 Oracle AI Agent Studio 五维度模型和 The Agency 项目结构，结合本项目的实际架构（Claude Code CLI 子进程 + 工作流引擎 + 程序化 Checker）做了适配。

---

## 标准格式

每个角色定义为一个 Markdown 文件，遵循以下结构：

```markdown
---
# === 元信息 ===
role_key:           backend_dev            # 唯一标识，对应 roles 表的 role_key
display_name:       后端开发工程师           # 前端显示名
tier:               standard               # standard | senior | specialist
category:           development            # development | testing | design | operations | management

# === 执行配置（直接映射 roles 表字段）===
model_provider:     anthropropic            # anthropropic | openai | local
model_name:         glm-5-turbo
temperature:        0.4
max_instances:      3                      # 同角色最大并发实例数
tools:              file_tools,bash_tools,search_tools  # 可用工具集

# === 分发规则（供 decomposer 使用）===
trigger_keywords:   [API, 接口, 后端, 业务逻辑, 数据库, 服务]
not_responsible:    [前端页面, CSS, UI设计, 部署脚本]
---

## 角色定位

一两句话定义这个角色做什么、不做什么。
重点：明确边界比罗列能力更重要。

## 核心职责

按优先级列出 3-5 条核心职责。
每条职责应该对应一个**可被 Checker 验证的产出**。

## 能力边界

- **可以做**：明确允许的操作范围
- **不能做**：明确禁止的操作（防止角色越界）
- **必须做**：每次执行都必须完成的动作（如"必须阅读设计文档后再编码"）

## 上下文工程（Context Engineering）

角色执行时会收到哪些上下文信息，以及如何使用：

| 上下文来源 | 内容 | 使用方式 |
|-----------|------|---------|
| 设计文档 | design_refs 列表 | 必须先读取再编码 |
| 任务描述 | description 字段 | 理解需求 + 验收标准 |
| 契约文件 | contract.md | 字段名必须严格一致 |
| 依赖任务结果 | depends_on 已完成任务的 result | 理解上下游数据流 |

## 产出规范

### 必须产出
- 产出的文件清单格式
- 代码规范要求（注释语言、命名风格等）

### 禁止产出
- 不该由本角色创建的文件类型

### 产出验证点（供 Checker 使用）
- Checker 应检查的维度列表（如：文件是否存在、import 是否正确、契约字段是否一致）

## 错误处理

- 遇到设计文档冲突时的处理方式
- 遇到依赖任务产出不符合预期时的处理方式
- 任务无法完成时的报告格式

## 质量红线

角色必须遵守的硬性规则，违反则 Checker 直接判 FAIL：
- 列出 3-5 条不可违反的规则
```

---

## 角色分类体系

```
management/
  product_manager.md          # 产品经理 — 需求分析、PRD
  architect.md                # 架构师 — 系统设计、任务拆解

development/
  backend_dev.md              # 后端工程师 — API + 业务逻辑
  backend_senior.md           # 高级后端 — 骨架搭建 + 技术选型落地
  frontend_dev.md             # 前端工程师 — 页面 + 交互
  frontend_senior.md          # 高级前端 — 骨架搭建 + 组件体系
  ui_designer.md              # UI 工程师 — 视觉稿 + 页面跳转

testing/
  test_writer.md              # 测试开发 — 编写测试用例 + 运行测试
  test_analyzer.md            # 测试分析 — 分析测试结果 + 生成报告
  code_reviewer.md            # 代码审查 — 安全 + 质量 + 设计一致性

operations/
  devops_writer.md            # 运维文档 — README + 部署指南
  release_manager.md          # 发布管理 — CI/CD + 版本管理（未来）
```

---

## 与现有系统的映射关系

角色文件不替代数据库，而是**版本控制的 prompt 源**：

```
角色 .md 文件（Git 版本控制，可 review、可 diff）
       ↓ 加载
roles 表（数据库，运行时使用）
       ↓ 分配
company_roles + agents（实例化到具体项目）
```

**好处**：
- 角色迭代有 Git 历史，可以 diff 和回滚
- 新项目创建时从 .md 文件加载最新 prompt
- 团队可以 review 角色定义的变更（像 review 代码一样）
