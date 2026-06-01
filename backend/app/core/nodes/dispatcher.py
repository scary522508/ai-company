"""Dispatcher 节点 - 任务分发 + Agent 分配"""
import logging
import os
from collections import Counter
from datetime import datetime
from sqlalchemy import select
from app.core.state import CompanyState

logger = logging.getLogger(__name__)


# 并行冲突检测时排除的公共文件（多个任务可安全并行修改的 import 注册文件）
_SHARED_FILES = frozenset({
    "__init__.py", "__init__.ts", "__init__.js",
})


def _detect_target_file_conflicts(
    ready_tasks: list[dict],
    dep_graph: dict,
    defer_counts: dict | None = None,
    max_defers: int = 3,
) -> tuple[list[dict], list[dict]]:
    """检测并行任务之间的 target_files 冲突，将冲突任务延迟到下一轮。

    策略：
    1. 构建文件 → 任务名的映射
    2. 对每个被多个任务声明的非公共文件，保留第一个任务，延迟其余任务
    3. 公共文件（__init__.py 等）不参与冲突检测
    4. 已被延迟超过 max_defers 次的任务强制放行（防止死循环）

    Args:
        ready_tasks: 本轮就绪的任务列表
        dep_graph: 依赖图
        defer_counts: 任务名 → 已被延迟次数的映射
        max_defers: 最大延迟次数，超过后强制执行

    Returns:
        (safe_tasks, deferred_tasks)
    """
    if len(ready_tasks) <= 1:
        return ready_tasks, []

    if defer_counts is None:
        defer_counts = {}

    # 文件路径 → 声明该文件的任务列表
    file_to_tasks: dict[str, list[int]] = {}
    for i, task in enumerate(ready_tasks):
        target_files = task.get("target_files", [])
        if not target_files:
            continue
        # 已被延迟超过阈值的任务强制放行
        task_name = task.get("name", "")
        if defer_counts.get(task_name, 0) >= max_defers:
            logger.info(f"[调度器] 任务 '{task_name}' 已被延迟 {defer_counts[task_name]} 次，强制放行")
            continue
        for f in target_files:
            f_norm = f.replace("\\", "/").strip()
            if not f_norm:
                continue
            # 跳过公共文件
            if os.path.basename(f_norm) in _SHARED_FILES:
                continue
            if f_norm not in file_to_tasks:
                file_to_tasks[f_norm] = []
            file_to_tasks[f_norm].append(i)

    # 找出有冲突的任务索引（同一文件被多个任务声明 → 保留第一个，延迟其余）
    deferred_indices = set()
    for file_path, indices in file_to_tasks.items():
        if len(indices) <= 1:
            continue
        # 保留第一个任务，延迟其余
        conflicting_tasks = [ready_tasks[idx]["name"] for idx in indices]
        logger.info(
            f"[调度器] 文件冲突: '{file_path}' 被 {len(indices)} 个并行任务声明: "
            f"{conflicting_tasks}，保留 '{ready_tasks[indices[0]]['name']}'，延迟其余"
        )
        for idx in indices[1:]:
            deferred_indices.add(idx)

    if not deferred_indices:
        return ready_tasks, []

    safe = [t for i, t in enumerate(ready_tasks) if i not in deferred_indices]
    deferred = [t for i, t in enumerate(ready_tasks) if i in deferred_indices]
    return safe, deferred


async def dispatcher_node(state: CompanyState) -> CompanyState:
    """
    根据依赖图找到就绪任务，分配给对应角色的 Agent。
    修复：不再跳过 errors 中的任务，而是检查 DB 中的 retry_count 是否已达上限。
    """
    tasks = state.get("tasks", [])
    dep_graph = state.get("dependency_graph", {})
    results = state.get("results", {})
    errors = state.get("errors", {})

    # 跨轮次文件冲突延迟计数器（防止死循环）
    defer_counts: dict[str, int] = state.get("_file_defer_counts", {})

    db = state.get("_db")
    company_id_str = state.get("company_id", "")

    # 从 DB 获取任务的实际状态
    db_task_map = {}
    if db and company_id_str:
        from sqlalchemy import select
        from app.models.task import Task
        db_result = await db.execute(
            select(Task).where(Task.company_id == int(company_id_str))
        )
        for t in db_result.scalars().all():
            db_task_map[t.name] = t

        # 僵尸 running 任务恢复：running 超过 30 分钟视为进程崩溃，重置为 pending
        import time as _time
        from datetime import datetime as _dt, timezone as _tz
        now = _dt.now(_tz.utc)
        for t in db_task_map.values():
            if t.status == "running" and t.started_at:
                elapsed = (now - t.started_at).total_seconds()
                if elapsed > 1800:  # 30 分钟
                    logger.warning(
                        f"[调度器] 僵尸任务恢复: '{t.name}' running 已 {int(elapsed)}s，重置为 pending"
                    )
                    t.status = "pending"
                    t.error_message = f"自动恢复: running 超时 {int(elapsed)}s，疑似进程崩溃"
        try:
            await db.commit()
        except Exception:
            pass

    # 找到所有未完成的任务：排除已在 results 中的、已失败（达重试上限）的、已取消的、被取代的
    failed_task_names = set()
    pending_tasks = []
    MAX_RETRIES = 2

    for t in tasks:
        name = t["name"]
        if name in results:
            continue
        # 检查 DB 状态
        db_t = db_task_map.get(name)
        if db_t:
            if db_t.status in ("cancelled", "superseded"):
                continue
            if db_t.status == "done":
                # DB 已完成但 results 中没有（resume 场景），从 DB 恢复结果
                result_text = db_t.result or ""
                has_files = "<<<FILE:" in result_text or "<<<EDIT:" in result_text
                if result_text and (len(result_text) > 10 or has_files):
                    results[name] = db_t.result
                    logger.info(f"[调度器] 恢复已完成任务结果: {name} (result_len={len(result_text)})")
                else:
                    # result 为空/过短且无文件产出，需要重新执行
                    db_t.status = "pending"
                    logger.info(f"[调度器] 重置空产出任务为 pending: {name}")
                continue
            if db_t.status == "failed":
                # 模型无响应错误不重试，直接标记永久失败
                err_msg = db_t.error_message or ""
                if "模型无响应" in err_msg:
                    failed_task_names.add(name)
                    logger.info(f"[调度器] 任务 '{name}' 模型无响应，跳过重试直接标记失败")
                    continue
                retry_count = db_t.retry_count or 0
                if retry_count < MAX_RETRIES:
                    # 自动重试：重置为 pending
                    db_t.status = "pending"
                    db_t.retry_count = retry_count + 1
                    logger.info(f"[调度器] 自动重试任务 '{name}' (第 {retry_count + 1}/{MAX_RETRIES} 次)")
                else:
                    failed_task_names.add(name)
                    logger.info(f"[调度器] 任务 '{name}' 已达重试上限 ({MAX_RETRIES} 次)，标记为永久失败")
                    continue
            # revision_requested 的任务视为可重新执行
            # 清除其 results 中的旧结果
            if db_t.status == "revision_requested":
                results.pop(name, None)
        pending_tasks.append(t)

    if not pending_tasks:
        if not tasks:
            # 没有任何任务（拆解阶段中断/失败），不能算完成
            state["stage"] = "failed"
            state["errors"] = {
                **state.get("errors", {}),
                "__dispatcher__": "没有可执行的任务（任务可能尚未拆解完成）",
            }
            logger.warning("[调度器] 任务列表为空，标记为 failed")
        elif failed_task_names:
            state["stage"] = "failed"
            state["errors"] = {
                **state.get("errors", {}),
                "__dispatcher__": f"以下任务执行失败: {', '.join(failed_task_names)}"
            }
            logger.info(f"[调度器] 工作流完成，但有失败任务: {', '.join(failed_task_names)}")
        else:
            # 所有任务都已完成/取消/取代，检查是否真的有完成的任务
            done_count = sum(1 for n in tasks if n["name"] in results)
            if done_count > 0:
                state["stage"] = "completed"
                logger.info(f"[调度器] 所有任务已完成 (共 {len(tasks)} 个, 完成 {done_count} 个)")
            else:
                # 没有完成的任务，也没有失败的，可能是全部被取消
                state["stage"] = "failed"
                state["errors"] = {
                    **state.get("errors", {}),
                    "__dispatcher__": f"没有任务成功完成 (共 {len(tasks)} 个任务)",
                }
                logger.warning(f"[调度器] 无任务完成且无失败任务，标记为 failed (共 {len(tasks)} 个)")
        state["updated_at"] = datetime.now().isoformat()
        return state

    # 找到就绪任务（所有依赖已完成）
    ready_tasks = []
    for task in pending_tasks:
        deps = dep_graph.get(task["name"], [])
        all_done = all(dep in results for dep in deps)
        if all_done:
            ready_tasks.append(task)

    # 产出文件数硬限制：target_files > 20 的任务需要拆分
    MAX_TARGET_FILES = 20
    oversized = []
    normal_sized = []
    for task in ready_tasks:
        tf = task.get("target_files", [])
        if len(tf) > MAX_TARGET_FILES:
            oversized.append(task)
            logger.warning(
                f"[调度器] 任务 '{task['name']}' 声明 {len(tf)} 个目标文件（限制 {MAX_TARGET_FILES}），"
                f"标记为需要拆分"
            )
        else:
            normal_sized.append(task)
    if oversized:
        # 标记为 failed，提示需要拆分
        for task in oversized:
            task_name = task["name"]
            errors[task_name] = (
                f"任务目标文件过多（{len(task.get('target_files', []))} 个），"
                f"超过限制（{MAX_TARGET_FILES}）。请将此任务拆分为多个子任务。"
            )
            if db and company_id_str:
                try:
                    from app.models.task import Task as TaskModel
                    db_result = await db.execute(
                        select(TaskModel).where(
                            TaskModel.company_id == int(company_id_str),
                            TaskModel.name == task_name,
                        )
                    )
                    db_task = db_result.scalar_one_or_none()
                    if db_task:
                        db_task.status = "failed"
                        db_task.error_message = errors[task_name]
                        db_task.error_type = "OVERSIZED"
                        await db.commit()
                except Exception:
                    pass
        state["errors"] = errors
        ready_tasks = normal_sized

    logger.info(f"[调度器] 待执行: {len(pending_tasks)} | 就绪: {len(ready_tasks)} | 已完成: {len(results)}")

    # 提交重试状态的修改
    if db and company_id_str:
        try:
            await db.commit()
        except Exception:
            pass

    # 将 role_requirements 持久化到 Company 表
    role_reqs = state.get("role_requirements")
    if role_reqs and db and company_id_str:
        try:
            from app.models.company import Company
            db_result = await db.execute(
                select(Company).where(Company.id == int(company_id_str))
            )
            company = db_result.scalar_one_or_none()
            if company and not company.role_requirements:
                company.role_requirements = role_reqs
                await db.commit()
        except Exception:
            pass

    # 并发控制：按角色 max_instances 限制同角色同时运行的任务数
    # 1) DB 中正在运行的任务（上一轮分发的、尚未完成的）
    running_role_counts: Counter = Counter()
    if db and company_id_str:
        from sqlalchemy import select
        from app.models.task import Task
        running_result = await db.execute(
            select(Task.role_key).where(
                Task.company_id == int(company_id_str),
                Task.status == "running",
            )
        )
        running_role_counts = Counter(row[0] for row in running_result.fetchall())

    # 2) 本轮即将分发的就绪任务之间也不能超过 max_instances
    dispatched_role_counts: Counter = Counter()

    # 预加载角色的 max_instances 配置（优先从 DB Role 表读取）
    DEFAULT_MAX_INSTANCES = 5
    role_max_instances: dict[str, int] = {}
    if db and company_id_str:
        try:
            from app.models.company import Role
            _role_result = await db.execute(select(Role))
            for _r in _role_result.scalars().all():
                if _r.max_instances and _r.max_instances > 0:
                    role_max_instances[_r.role_key] = _r.max_instances
        except Exception:
            pass
    for task in ready_tasks:
        role = task.get("role_key", "")
        if role not in role_max_instances:
            role_max_instances[role] = DEFAULT_MAX_INSTANCES

    non_conflicting = []
    deferred_conflict = []
    for task in ready_tasks:
        role = task.get("role_key", "")
        max_inst = role_max_instances.get(role, 3)
        running_count = running_role_counts.get(role, 0)
        dispatched_count = dispatched_role_counts.get(role, 0)

        if running_count + dispatched_count >= max_inst:
            deferred_conflict.append(task)
        else:
            non_conflicting.append(task)
            dispatched_role_counts[role] += 1

    if deferred_conflict:
        logger.info(f"[调度器] 延迟 {len(deferred_conflict)} 个任务（角色冲突）: "
                     f"{[t['name'] for t in deferred_conflict]}")
        ready_tasks = non_conflicting

    # 并行任务文件冲突检测：检查 target_files 重叠，重叠任务串行化
    ready_tasks, file_deferred = _detect_target_file_conflicts(
        ready_tasks, dep_graph, defer_counts=defer_counts,
    )
    if file_deferred:
        # 更新延迟计数器
        for t in file_deferred:
            tname = t.get("name", "")
            defer_counts[tname] = defer_counts.get(tname, 0) + 1
        logger.info(f"[调度器] 延迟 {len(file_deferred)} 个任务（文件冲突）: "
                     f"{[t['name'] for t in file_deferred]}")
    # 将延迟计数器写回 state
    state["_file_defer_counts"] = defer_counts

    if not ready_tasks:
        # 没有就绪任务，判断是否应该失败
        # 只有当所有 pending 任务都依赖某个失败任务时，才标记 failed
        # 如果仍有不依赖失败任务的 pending 任务，说明可能存在循环依赖
        if failed_task_names:
            # 检查是否有 pending 任务不依赖任何失败任务
            blocked = True
            for task in pending_tasks:
                deps = dep_graph.get(task["name"], [])
                # 如果这个任务不依赖任何失败任务，说明还有希望
                if not any(dep in failed_task_names for dep in deps):
                    blocked = False
                    break
            if blocked:
                state["stage"] = "failed"
                state["errors"] = {
                    **state.get("errors", {}),
                    "__dispatcher__": f"以下任务失败，且阻塞了所有剩余任务: {', '.join(failed_task_names)}"
                }
                state["updated_at"] = datetime.now().isoformat()
                return state
            # 还有不依赖失败任务的任务可以执行，但暂时没有就绪的
            # 可能是依赖还在进行中，不标记失败，让 workflow loop 继续
            logger.info(f"[调度器] 有任务失败 ({', '.join(failed_task_names)})，但仍有任务可继续，等待下次调度")
            return state
        else:
            # 没有失败任务但也没有就绪任务 — 可能是循环依赖
            # 检查所有 pending 任务的依赖是否形成了环
            has_circular = False
            for task in pending_tasks:
                deps = dep_graph.get(task["name"], [])
                # 如果某个 pending 任务的依赖全部是 pending 状态（不是 results/failed/cancelled），
                # 则可能存在循环依赖
                unresolved_deps = [d for d in deps if d in {t["name"] for t in pending_tasks}]
                if unresolved_deps and task["name"] in unresolved_deps:
                    has_circular = True
                    break

            if has_circular:
                state["stage"] = "failed"
                state["errors"] = {
                    **state.get("errors", {}),
                    "__dispatcher__": "无法找到就绪任务，可能存在循环依赖"
                }
            else:
                # 不是循环依赖，而是某个依赖永远无法完成（如被取消/取代的任务）
                state["stage"] = "failed"
                state["errors"] = {
                    **state.get("errors", {}),
                    "__dispatcher__": "无法找到就绪任务，存在不可满足的依赖关系"
                }
        state["updated_at"] = datetime.now().isoformat()
        return state

    # 标记就绪任务（将在 executor 中执行）
    logger.info(f"[调度器] 本批就绪任务: {[t['name'] + '(' + t.get('role_key','?') + ')' for t in ready_tasks]}")
    state["_ready_tasks"] = ready_tasks
    state["stage"] = "executing"
    state["updated_at"] = datetime.now().isoformat()
    return state
