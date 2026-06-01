import { create } from 'zustand';

/**
 * 本地执行缓存 - 追踪正在执行的任务和 Agent
 * 持久化到 localStorage，页面刷新后仍可恢复状态
 * 主要用于：
 * 1. 客户端侧显示执行中的任务/Agent 状态
 * 2. "中断全部"一键清理所有卡死的执行
 */

export interface RunningTask {
  taskId: string;
  projectId: string;
  taskName: string;
  assignedAgentId?: string | null;
  agentName?: string;
  startedAt: number; // Date.now()
}

interface ExecutionCache {
  runningTasks: RunningTask[];
  addRunningTask: (task: RunningTask) => void;
  removeRunningTask: (taskId: string) => void;
  updateRunningTask: (taskId: string, patch: Partial<RunningTask>) => void;
  clearAll: () => void;
  /** 清理超时的任务（超过 timeoutMs 毫秒），返回被清理的数量 */
  staleCount: () => number;
  /** 清理所有超时任务 */
  cleanupStale: (timeoutMs?: number) => number;
  /** 判断是否有正在执行的任务 */
  hasRunning: () => boolean;
}

const STORAGE_KEY = 'ai_company_execution_cache';

function loadFromStorage(): RunningTask[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return raw ? JSON.parse(raw) : [];
  } catch {
    return [];
  }
}

function saveToStorage(tasks: RunningTask[]) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(tasks));
  } catch {
    // localStorage full or unavailable
  }
}

export const useExecutionCache = create<ExecutionCache>((set, get) => ({
  runningTasks: loadFromStorage(),

  addRunningTask: (task) => {
    set((s) => {
      // 去重
      if (s.runningTasks.some((t) => t.taskId === task.taskId)) return s;
      const next = [...s.runningTasks, task];
      saveToStorage(next);
      return { runningTasks: next };
    });
  },

  removeRunningTask: (taskId) => {
    set((s) => {
      const next = s.runningTasks.filter((t) => t.taskId !== taskId);
      saveToStorage(next);
      return { runningTasks: next };
    });
  },

  updateRunningTask: (taskId, patch) => {
    set((s) => {
      const next = s.runningTasks.map((t) =>
        t.taskId === taskId ? { ...t, ...patch } : t
      );
      saveToStorage(next);
      return { runningTasks: next };
    });
  },

  clearAll: () => {
    set({ runningTasks: [] });
    saveToStorage([]);
  },

  staleCount: () => {
    const ONE_HOUR = 3600 * 1000;
    return get().runningTasks.filter((t) => Date.now() - t.startedAt > ONE_HOUR).length;
  },

  cleanupStale: (timeoutMs = 3600 * 1000) => {
    const now = Date.now();
    const stale = get().runningTasks.filter((t) => now - t.startedAt > timeoutMs);
    if (stale.length > 0) {
      const staleIds = new Set(stale.map((t) => t.taskId));
      set((s) => {
        const next = s.runningTasks.filter((t) => !staleIds.has(t.taskId));
        saveToStorage(next);
        return { runningTasks: next };
      });
    }
    return stale.length;
  },

  hasRunning: () => get().runningTasks.length > 0,
}));
