<div align="center">

# 🏢 AI Company

**AI-Driven Multi-Agent Collaboration Platform**
**AI 驱动的多 Agent 协同开发平台**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)](https://python.org)
[![React 19](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=white)](https://react.dev)
[![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16-336791?logo=postgresql&logoColor=white)](https://postgresql.org)

[English](#-english) · [中文](#-中文)

</div>

---

## 🇬🇧 English

### What is AI Company?

AI Company is an open-source platform that orchestrates multiple AI agents to collaboratively complete software development tasks. It simulates a real software studio where agents take on specialized roles — product manager, architect, developers, testers — and work together through a structured workflow pipeline.

### ✨ Key Features

- **🤖 Multi-Agent Workflow** — 11 specialized roles (PM, Architect, Backend/Frontend Dev, Tester, DevOps, etc.) collaborating through a structured pipeline
- **🔄 Intelligent Pipeline** — Planner → Architect → Decomposer → Executor → Checker, with automatic iteration on quality failures
- **🔌 Contract-Driven Development** — OpenAPI spec generation and contract compliance validation
- **⚡ Real-Time Monitoring** — WebSocket-powered dashboard showing agent status, task progress, and live logs
- **🎯 Maker-Checker Pattern** — Automatic code review with up to 3 iteration rounds
- **🛠 Flexible LLM Backend** — Supports OpenAI-compatible APIs (Zhipu AI, DeepSeek, OpenAI) and Anthropic-compatible endpoints
- **📊 Token & Cost Tracking** — Monitor AI usage and costs per project

### 🏗 Architecture

```
                    ┌─────────────────────────────────────────┐
                    │            React Frontend               │
                    │   Ant Design · Zustand · WebSocket      │
                    └──────────────┬──────────────────────────┘
                                   │ REST API / WebSocket
                    ┌──────────────▼──────────────────────────┐
                    │          FastAPI Backend                 │
                    │  ┌───────────────────────────────────┐  │
                    │  │     LangGraph Workflow Engine      │  │
                    │  │  Planner → Architect → Decomposer  │  │
                    │  │    → Executor(s) → Checker → Done  │  │
                    │  └───────────────────────────────────┘  │
                    │  SQLAlchemy · Pydantic · WebSocket       │
                    └──┬──────────┬──────────┬───────────────┘
                       │          │          │
              ┌────────▼──┐ ┌────▼─────┐ ┌──▼──────────────┐
              │ PostgreSQL │ │  Redis   │ │  LLM APIs       │
              │    16      │ │    7     │ │ (Claude/GPT/..) │
              └───────────┘ └──────────┘ └─────────────────┘
```

### 🛠 Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | FastAPI + SQLAlchemy (async) + WebSocket + Pydantic |
| Agent Engine | LangChain + LangGraph + Claude Code CLI |
| Frontend | React 19 + Ant Design 6 + Zustand 5 + Vite |
| Database | PostgreSQL 16 |
| Cache | Redis 7 |
| Testing | pytest + Vitest |

### 🚀 Quick Start

#### Prerequisites

- Python 3.12+
- Node.js 18+
- Docker & Docker Compose
- An AI API key (Zhipu AI, DeepSeek, OpenAI, or Anthropic)

#### Step 1: Clone & Configure

```bash
git clone https://github.com/<your-username>/ai-company.git
cd ai-company

# Configure environment variables
cp .env.example .env
# Edit .env — set POSTGRES_PASSWORD, OPENAI_API_KEY (or ANTHROPIC_API_KEY)
```

See [.env.example](.env.example) for all available configuration options.

#### Step 2: Start Infrastructure

```bash
cd docker
docker compose up -d
cd ..
```

This starts PostgreSQL 16 and Redis 7 with health checks.

#### Step 3: Start Backend

```bash
cd backend
pip install -r requirements.txt
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

API documentation available at: http://localhost:8000/docs

#### Step 4: Start Frontend

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:5173 in your browser.

### 🎭 Role System

The platform includes 11 predefined roles organized in 4 categories:

| Category | Roles |
|----------|-------|
| **Management** | System Architect, Product Manager |
| **Development** | Backend Developer, Senior Backend Developer, Frontend Developer, Senior Frontend Developer, UI Designer |
| **Testing** | Test Writer, Code Reviewer, Integration Tester |
| **Operations** | DevOps Writer |

Each role has detailed prompt engineering covering: role positioning, capability boundaries, output specifications, and error handling.

See [backend/roles/](backend/roles/) for all role definitions.

### 🔄 Workflow Pipeline

1. **Planner** — Analyzes requirements and generates a project plan
2. **Architect** — Designs system architecture and generates OpenAPI specs
3. **Decomposer** — Breaks architecture into executable sub-tasks
4. **Executor(s)** — Each sub-task is assigned to a specialized agent
5. **Checker** — Reviews output quality, initiates rework if needed (up to 3 iterations)

### 📁 Project Structure

```
ai-company/
├── backend/
│   ├── app/
│   │   ├── core/           # Workflow engine (nodes, graph, state, tools)
│   │   ├── models/         # SQLAlchemy models
│   │   ├── routers/        # API endpoints
│   │   ├── schemas/        # Pydantic schemas
│   │   ├── services/       # Business logic
│   │   └── websocket/      # WebSocket event system
│   ├── roles/              # Agent role definitions (11 roles)
│   ├── tests/              # pytest test suite
│   └── config.yaml         # Workflow & model configuration
├── frontend/
│   └── src/
│       ├── components/     # React components
│       ├── hooks/          # Custom React hooks
│       ├── store/          # Zustand state management
│       └── api/            # API client layer
├── docker/
│   ├── docker-compose.yaml # PostgreSQL + Redis
│   └── init.sql            # Database schema & seed data
├── docs/                   # Project documentation
├── role-examples/          # Example role definitions
├── .env.example            # Environment variable template
├── LICENSE                 # MIT License
└── CONTRIBUTING.md         # Contribution guidelines
```

### 🧪 Testing

```bash
# Backend tests
cd backend
pytest

# Frontend tests
cd frontend
npm test
```

### 📖 Documentation

- [API Docs](http://localhost:8000/docs) — FastAPI auto-generated Swagger UI
- [Production Readiness Gap Analysis](docs/production-readiness-gap-analysis.md)
- [Quality Roadmap (72→95)](docs/quality-roadmap-72-to-95.md)
- [Role Standard Format](role-standard-format.md)

### 🤝 Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, code style, and PR guidelines.

### 📄 License

This project is licensed under the [MIT License](LICENSE).

---

## 🇨🇳 中文

### AI Company 是什么？

AI Company 是一个开源的多 AI Agent 协同平台，模拟真实软件工作室的工作方式。多个 AI Agent 扮演产品经理、架构师、开发工程师、测试工程师等专业角色，通过结构化的工作流管道协同完成软件开发任务。

### ✨ 核心特性

- **🤖 多 Agent 工作流** — 11 个专业角色通过结构化管道协同工作
- **🔄 智能管道** — Planner → Architect → Decomposer → Executor → Checker，质量不达标自动迭代
- **🔌 契约驱动开发** — 自动生成 OpenAPI 规范并进行合规校验
- **⚡ 实时监控** — WebSocket 驱动的仪表盘，展示 Agent 状态、任务进度和实时日志
- **🎯 制作者-检查者模式** — 自动代码审查，最多 3 轮迭代
- **🛠 灵活的 LLM 后端** — 支持兼容 OpenAI 的接口（智谱AI、DeepSeek、OpenAI）和 Anthropic 接口
- **📊 Token 与成本追踪** — 监控每个项目的 AI 使用量和成本

### 🚀 快速开始

#### 前置条件

- Python 3.12+
- Node.js 18+
- Docker 和 Docker Compose
- AI API 密钥（智谱AI、DeepSeek、OpenAI 或 Anthropic）

#### 第 1 步：克隆与配置

```bash
git clone https://github.com/<your-username>/ai-company.git
cd ai-company

# 配置环境变量
cp .env.example .env
# 编辑 .env — 设置 POSTGRES_PASSWORD、OPENAI_API_KEY（或 ANTHROPIC_API_KEY）
```

详见 [.env.example](.env.example) 了解所有配置项。

#### 第 2 步：启动基础设施

```bash
cd docker
docker compose up -d
cd ..
```

启动 PostgreSQL 16 和 Redis 7。

#### 第 3 步：启动后端

```bash
cd backend
pip install -r requirements.txt
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

API 文档：http://localhost:8000/docs

#### 第 4 步：启动前端

```bash
cd frontend
npm install
npm run dev
```

浏览器打开 http://localhost:5173

### 🎭 角色系统

平台包含 11 个预定义角色，分为 4 大类：

| 类别 | 角色 |
|------|------|
| **管理** | 系统架构师、产品经理 |
| **开发** | 后端工程师、高级后端工程师、前端工程师、高级前端工程师、UI 设计师 |
| **测试** | 测试工程师、代码审查工程师、集成测试工程师 |
| **运维** | DevOps 文档工程师 |

每个角色都有详细的提示词工程，覆盖：角色定位、能力边界、输出规范和错误处理。

详见 [backend/roles/](backend/roles/)。

### 🔄 工作流管道

1. **Planner（规划器）** — 分析需求并生成项目计划
2. **Architect（架构师）** — 设计系统架构并生成 OpenAPI 规范
3. **Decomposer（拆解器）** — 将架构拆解为可执行的子任务
4. **Executor（执行器）** — 每个子任务分配给专业 Agent 执行
5. **Checker（检查器）** — 审查输出质量，不合格则触发返工（最多 3 轮迭代）

### 🧪 测试

```bash
# 后端测试
cd backend && pytest

# 前端测试
cd frontend && npm test
```

### 🤝 贡献

请参阅 [CONTRIBUTING.md](CONTRIBUTING.md) 了解开发环境搭建、代码风格和 PR 指南。

### 📄 许可证

本项目基于 [MIT 许可证](LICENSE) 开源。

---

<div align="center">

**Built with ❤️ using FastAPI, React, LangChain, and Claude Code**

</div>
