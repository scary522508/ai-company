"""
LangGraph Agent 核心 - 使用自定义编排替代 langgraph 包

由于 langgraph 在 Windows 上需要 Rust 编译 ormsgpack，
这里使用自定义的状态机 + LangChain 来实现相同的工作流。

架构与 langgraph 版本完全一致:
START → planner → reviewer(interrupt) → decomposer → dispatcher → executor → checker → 循环/END
"""
