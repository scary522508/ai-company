import { describe, it, expect, beforeEach } from 'vitest';
import { useExecutionCache } from '../executionCache';

describe('executionCache', () => {
  beforeEach(() => {
    useExecutionCache.getState().clearAll();
  });

  it('initializes with empty tasks', () => {
    expect(useExecutionCache.getState().runningTasks).toEqual([]);
  });

  it('adds a running task', () => {
    useExecutionCache.getState().addRunningTask({
      taskId: 'task_1',
      projectId: 'proj_1',
      taskName: 'Implement API',
      startedAt: Date.now(),
    });
    const { runningTasks } = useExecutionCache.getState();
    expect(runningTasks).toHaveLength(1);
    expect(runningTasks[0].taskId).toBe('task_1');
  });

  it('deduplicates tasks with same taskId', () => {
    const { addRunningTask } = useExecutionCache.getState();
    addRunningTask({
      taskId: 'task_1',
      projectId: 'proj_1',
      taskName: 'Task 1',
      startedAt: Date.now(),
    });
    addRunningTask({
      taskId: 'task_1',
      projectId: 'proj_1',
      taskName: 'Task 1 Updated',
      startedAt: Date.now(),
    });
    expect(useExecutionCache.getState().runningTasks).toHaveLength(1);
    expect(useExecutionCache.getState().runningTasks[0].taskName).toBe('Task 1');
  });

  it('removes a running task', () => {
    const { addRunningTask, removeRunningTask } = useExecutionCache.getState();
    addRunningTask({ taskId: 'task_1', projectId: 'p1', taskName: 'T1', startedAt: 100 });
    addRunningTask({ taskId: 'task_2', projectId: 'p1', taskName: 'T2', startedAt: 100 });
    removeRunningTask('task_1');
    const tasks = useExecutionCache.getState().runningTasks;
    expect(tasks).toHaveLength(1);
    expect(tasks[0].taskId).toBe('task_2');
  });

  it('removes non-existent task without error', () => {
    useExecutionCache.getState().removeRunningTask('nonexistent');
    expect(useExecutionCache.getState().runningTasks).toEqual([]);
  });

  it('updates a running task', () => {
    const { addRunningTask, updateRunningTask } = useExecutionCache.getState();
    addRunningTask({ taskId: 'task_1', projectId: 'p1', taskName: 'T1', startedAt: 100 });
    updateRunningTask('task_1', { taskName: 'Updated T1', agentName: 'Agent1' });
    const task = useExecutionCache.getState().runningTasks[0];
    expect(task.taskName).toBe('Updated T1');
    expect(task.agentName).toBe('Agent1');
  });

  it('clears all tasks', () => {
    const { addRunningTask, clearAll } = useExecutionCache.getState();
    addRunningTask({ taskId: 't1', projectId: 'p1', taskName: 'T1', startedAt: 100 });
    addRunningTask({ taskId: 't2', projectId: 'p1', taskName: 'T2', startedAt: 100 });
    clearAll();
    expect(useExecutionCache.getState().runningTasks).toEqual([]);
  });

  it('hasRunning returns correct state', () => {
    const { addRunningTask, hasRunning } = useExecutionCache.getState();
    expect(hasRunning()).toBe(false);
    addRunningTask({ taskId: 't1', projectId: 'p1', taskName: 'T1', startedAt: 100 });
    expect(useExecutionCache.getState().hasRunning()).toBe(true);
  });

  it('staleCount returns number of tasks older than 1 hour', () => {
    const { addRunningTask } = useExecutionCache.getState();
    const now = Date.now();
    addRunningTask({ taskId: 'old', projectId: 'p1', taskName: 'Old', startedAt: now - 3700000 });
    addRunningTask({ taskId: 'new', projectId: 'p1', taskName: 'New', startedAt: now });
    expect(useExecutionCache.getState().staleCount()).toBe(1);
  });

  it('cleanupStale removes stale tasks', () => {
    const { addRunningTask } = useExecutionCache.getState();
    const now = Date.now();
    addRunningTask({ taskId: 'old', projectId: 'p1', taskName: 'Old', startedAt: now - 3700000 });
    addRunningTask({ taskId: 'new', projectId: 'p1', taskName: 'New', startedAt: now });
    const removed = useExecutionCache.getState().cleanupStale(3600000);
    expect(removed).toBe(1);
    expect(useExecutionCache.getState().runningTasks).toHaveLength(1);
    expect(useExecutionCache.getState().runningTasks[0].taskId).toBe('new');
  });

  it('cleanupStale with custom timeout', () => {
    const { addRunningTask } = useExecutionCache.getState();
    const now = Date.now();
    addRunningTask({ taskId: 't1', projectId: 'p1', taskName: 'T1', startedAt: now - 5000 });
    addRunningTask({ taskId: 't2', projectId: 'p1', taskName: 'T2', startedAt: now });
    const removed = useExecutionCache.getState().cleanupStale(3000); // 3s
    expect(removed).toBe(1);
    expect(useExecutionCache.getState().runningTasks).toHaveLength(1);
  });

  it('cleanupStale returns 0 when no stale tasks', () => {
    const { addRunningTask } = useExecutionCache.getState();
    addRunningTask({ taskId: 'fresh', projectId: 'p1', taskName: 'Fresh', startedAt: Date.now() });
    const removed = useExecutionCache.getState().cleanupStale();
    expect(removed).toBe(0);
    expect(useExecutionCache.getState().runningTasks).toHaveLength(1);
  });

  it('persists to localStorage on add', () => {
    useExecutionCache.getState().addRunningTask({
      taskId: 't1', projectId: 'p1', taskName: 'T1', startedAt: 100,
    });
    const stored = localStorage.getItem('ai_company_execution_cache');
    expect(stored).not.toBeNull();
    const parsed = JSON.parse(stored!);
    expect(parsed).toHaveLength(1);
  });

  it('persists clear to localStorage', () => {
    useExecutionCache.getState().addRunningTask({
      taskId: 't1', projectId: 'p1', taskName: 'T1', startedAt: 100,
    });
    useExecutionCache.getState().clearAll();
    expect(localStorage.getItem('ai_company_execution_cache')).toBe('[]');
  });
});
