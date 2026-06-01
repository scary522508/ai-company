# Contributing to AI Company / 贡献指南

Thank you for your interest in contributing to AI Company! This guide will help you get started.

感谢你对 AI Company 项目的关注！本指南将帮助你快速上手。

---

## 🐛 Bug Reports / Bug 报告

**English:** Please use [GitHub Issues](../../issues) to report bugs. Include:

1. Steps to reproduce / 复现步骤
2. Expected behavior / 期望行为
3. Actual behavior / 实际行为
4. Environment info (Python version, Node version, OS) / 环境信息

**中文：** 请使用 [GitHub Issues](../../issues) 报告 Bug，包含复现步骤、期望行为和实际行为。

---

## 🔀 Pull Request Process / PR 流程

1. **Fork** the repository / Fork 本仓库
2. Create a feature branch / 创建功能分支:
   ```bash
   git checkout -b feature/your-feature-name
   ```
3. Make your changes / 进行修改
4. Ensure tests pass / 确保测试通过:
   ```bash
   # Backend
   cd backend && pytest

   # Frontend
   cd frontend && npm test
   ```
5. Commit with conventional format / 使用约定式提交格式:
   ```
   feat: add new feature
   fix: resolve issue with X
   docs: update README
   refactor: clean up module Y
   ```
6. Push and create a Pull Request / 推送并创建 PR

---

## 🛠 Development Setup / 开发环境搭建

### Prerequisites / 前置条件

- Python 3.12+
- Node.js 18+
- Docker & Docker Compose
- Git

### Steps / 步骤

```bash
# 1. Clone / 克隆
git clone https://github.com/<your-username>/ai-company.git
cd ai-company

# 2. Configure environment / 配置环境变量
cp .env.example .env
# Edit .env with your API keys and database password
# 编辑 .env，填入你的 API 密钥和数据库密码

# 3. Start infrastructure / 启动基础设施
cd docker && docker compose up -d && cd ..

# 4. Start backend / 启动后端
cd backend
pip install -r requirements.txt
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# 5. Start frontend / 启动前端 (in a new terminal / 新终端)
cd frontend
npm install
npm run dev
```

---

## 📏 Code Style / 代码风格

### Python (Backend)

- Follow **PEP 8** conventions
- Use **ruff** for linting: `ruff check .`
- Use **type annotations** on all function signatures
- Max line length: 120 characters

### TypeScript (Frontend)

- Follow existing ESLint configuration
- Use **Prettier** for formatting
- Prefer functional components with hooks

---

## ✅ Testing / 测试

### Backend

```bash
cd backend
pytest                          # Run all tests
pytest tests/test_nodes.py      # Run specific test file
pytest --cov=app                # Run with coverage
```

### Frontend

```bash
cd frontend
npm test                        # Run all tests
npm run test:coverage           # Run with coverage
```

We aim for **80%+ test coverage** on new code.

我们期望新代码的测试覆盖率达到 **80% 以上**。

---

## 📋 Commit Convention / 提交规范

| Type / 类型 | Description / 说明 |
|-------------|---------------------|
| `feat` | New feature / 新功能 |
| `fix` | Bug fix / Bug 修复 |
| `refactor` | Code refactoring / 代码重构 |
| `docs` | Documentation / 文档 |
| `test` | Adding tests / 添加测试 |
| `chore` | Build/tooling changes / 构建/工具变更 |
| `perf` | Performance improvement / 性能优化 |

---

## 📜 License / 许可证

By contributing, you agree that your contributions will be licensed under the [MIT License](LICENSE).

参与贡献即表示你同意你的代码将在 [MIT 许可证](LICENSE) 下发布。

---

Thank you for contributing! 🎉

感谢你的贡献！🎉
