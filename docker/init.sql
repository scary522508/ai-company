-- AI Company Database Schema
-- PostgreSQL 16
-- All IDs use Snowflake (BIGINT)

-- ============================================================
-- 角色表 (全局角色库，可复用到不同公司)
-- ============================================================
CREATE TABLE roles (
    id              BIGINT PRIMARY KEY,
    role_key        TEXT NOT NULL UNIQUE,
    display_name    TEXT NOT NULL,
    system_prompt   TEXT NOT NULL DEFAULT '',
    model_provider  TEXT DEFAULT 'anthropic',
    model_name      TEXT DEFAULT 'glm-5.1',
    temperature     FLOAT DEFAULT 0.5,
    max_instances   INT DEFAULT 3,
    tools           TEXT[] DEFAULT '{}',
    is_preset       BOOLEAN DEFAULT FALSE,
    api_base        TEXT DEFAULT '',
    api_key         TEXT DEFAULT '',
    created_at      TIMESTAMP DEFAULT NOW()
);

-- ============================================================
-- 公司表（公司=项目）
-- ============================================================
CREATE TABLE companies (
    id              BIGINT PRIMARY KEY,
    name            TEXT NOT NULL,
    description     TEXT,
    workdir         TEXT NOT NULL DEFAULT '',
    requirement     TEXT NOT NULL DEFAULT '',
    analysis_report TEXT,
    product_doc     TEXT,
    status          TEXT NOT NULL DEFAULT 'draft',
    created_at      TIMESTAMP DEFAULT NOW(),
    updated_at      TIMESTAMP DEFAULT NOW()
);

-- ============================================================
-- 公司-角色关联表
-- ============================================================
CREATE TABLE company_roles (
    id              BIGINT PRIMARY KEY,
    company_id      BIGINT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    role_id         BIGINT NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    instance_count  INT NOT NULL DEFAULT 1,
    created_at      TIMESTAMP DEFAULT NOW(),
    UNIQUE(company_id, role_id)
);

-- ============================================================
-- Agent 实例表
-- ============================================================
CREATE TABLE agents (
    id              BIGINT PRIMARY KEY,
    company_role_id BIGINT NOT NULL REFERENCES company_roles(id) ON DELETE CASCADE,
    instance_index  INT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'idle',
    current_task_id BIGINT,
    last_heartbeat  TIMESTAMP,
    created_at      TIMESTAMP DEFAULT NOW(),
    UNIQUE(company_role_id, instance_index)
);

-- ============================================================
-- 任务表
-- ============================================================
CREATE TABLE tasks (
    id              BIGINT PRIMARY KEY,
    company_id      BIGINT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    parent_task_id  BIGINT REFERENCES tasks(id),
    assigned_agent_id BIGINT,
    role_key        TEXT NOT NULL,
    name            TEXT NOT NULL,
    description     TEXT,
    status          TEXT NOT NULL DEFAULT 'pending',
    result          TEXT,
    error_message   TEXT,
    priority        INT DEFAULT 0,
    iteration_count INT DEFAULT 0,
    max_iterations  INT DEFAULT 3,
    retry_count     INT DEFAULT 0,
    max_retries     INT DEFAULT 2,
    feedback        TEXT,
    created_at      TIMESTAMP DEFAULT NOW(),
    started_at      TIMESTAMP,
    completed_at    TIMESTAMP
);

-- ============================================================
-- 任务依赖关系表
-- ============================================================
CREATE TABLE task_dependencies (
    id          BIGINT PRIMARY KEY,
    task_id     BIGINT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    depends_on  BIGINT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    created_at  TIMESTAMP DEFAULT NOW(),
    UNIQUE(task_id, depends_on),
    CHECK (task_id != depends_on)
);

-- ============================================================
-- Agent 日志表
-- ============================================================
CREATE TABLE agent_logs (
    id          BIGINT PRIMARY KEY,
    agent_id    BIGINT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
    task_id     BIGINT,
    level       TEXT NOT NULL DEFAULT 'info',
    message     TEXT NOT NULL,
    metadata    JSONB DEFAULT '{}',
    created_at  TIMESTAMP DEFAULT NOW()
);

-- ============================================================
-- 工作流审核记录表
-- ============================================================
CREATE TABLE workflow_reviews (
    id              BIGINT PRIMARY KEY,
    company_id      BIGINT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    review_type     TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending',
    reviewer_comment TEXT,
    reviewed_at     TIMESTAMP,
    created_at      TIMESTAMP DEFAULT NOW()
);

-- ============================================================
-- 需求版本快照表
-- ============================================================
CREATE TABLE company_versions (
    id              BIGINT PRIMARY KEY,
    company_id      BIGINT NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    version         INT NOT NULL DEFAULT 1,
    requirement     TEXT NOT NULL,
    change_summary  TEXT,
    created_at      TIMESTAMP DEFAULT NOW(),
    UNIQUE(company_id, version)
);

-- ============================================================
-- 索引
-- ============================================================
CREATE INDEX idx_tasks_company_id ON tasks(company_id);
CREATE INDEX idx_tasks_status ON tasks(status);
CREATE INDEX idx_tasks_assigned_agent ON tasks(assigned_agent_id);
CREATE INDEX idx_tasks_role_key ON tasks(role_key);
CREATE INDEX idx_agent_logs_agent_id ON agent_logs(agent_id);
CREATE INDEX idx_agent_logs_created_at ON agent_logs(created_at);
CREATE INDEX idx_agents_status ON agents(status);
CREATE INDEX idx_company_roles_company_id ON company_roles(company_id);
CREATE INDEX idx_company_versions_company_id ON company_versions(company_id);

-- ============================================================
-- 种子数据：预设 5 个角色（ID 使用固定雪花值 1-5）
-- ============================================================
INSERT INTO roles (id, role_key, display_name, system_prompt, model_provider, model_name, temperature, tools) VALUES
(1, 'product_manager', '产品经理',
'你是一位资深产品经理。你的职责是:
1. 分析用户需求，理解业务目标
2. 生成详细的需求分析报告
3. 规划产品功能模块和优先级
请用中文输出，保持专业但易懂。',
'anthropic', 'glm-5-turbo', 0.3, '{}'),

(2, 'architect', '架构师',
'你是一位技术架构师。你的职责是:
1. 根据需求分析设计系统架构
2. 制定技术选型和模块划分
3. 定义 API 接口和数据模型
4. 将需求拆解为可执行的开发任务
请用中文输出 JSON 格式的任务列表。',
'anthropic', 'glm-5-turbo', 0.5, '{file_tools}'),

(3, 'backend_dev', '后端工程师',
'你是一位高级后端开发工程师。你的职责是:
1. 根据任务描述编写高质量的后端代码
2. 遵循最佳实践和设计模式
3. 编写对应的测试代码
使用中文注释。',
'anthropic', 'glm-5-turbo', 0.4, '{file_tools,bash_tools,search_tools}'),

(4, 'frontend_dev', '前端工程师',
'你是一位高级前端开发工程师。你的职责是:
1. 根据任务描述编写 React + TypeScript 前端代码
2. 使用 Ant Design 组件库
3. 确保UI美观、交互流畅',
'anthropic', 'glm-5-turbo', 0.5, '{file_tools,search_tools}'),

(5, 'qa_engineer', '测试工程师',
'你是一位测试工程师。你的职责是:
1. 审查代码质量
2. 发现潜在的 bug 和安全问题
3. 给出修改建议
以结构化的方式输出审查报告。',
'anthropic', 'glm-5-turbo', 0.2, '{file_tools,bash_tools,search_tools}'),

(6, 'test_writer', '测试开发工程师',
'你是一位测试开发工程师。你的职责是:
1. 为已完成的代码编写单元测试和集成测试
2. 运行测试并报告真实结果（通过/失败）
3. 分析测试失败原因，区分测试用例问题和代码 bug
使用 pytest 编写测试，确保测试可独立运行。',
'anthropic', 'glm-5-turbo', 0.3, '{file_tools,bash_tools,search_tools}'),

(7, 'code_reviewer', '代码审查工程师',
'你是一位代码审查工程师。你的职责是:
1. 检查代码中的安全漏洞（SQL 注入、XSS、硬编码密钥等）
2. 验证代码实现是否与设计文档一致
3. 检查错误处理、边界条件、性能瓶颈
4. 输出结构化审查报告（blocker/warning/info）',
'anthropic', 'glm-5-turbo', 0.2, '{file_tools,search_tools}');
