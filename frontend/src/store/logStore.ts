import { create } from 'zustand';
import { logsApi } from '../api/companies';

export interface LogEntry {
  agent_id?: string;
  task_id?: string;
  level: string;
  message: string;
  timestamp: string;
}

interface LogStore {
  logs: LogEntry[];
  addLog: (entry: LogEntry) => void;
  addLogs: (entries: LogEntry[]) => void;
  clearLogs: () => void;
  loadLogs: (companyId: string) => Promise<void>;
}

const MAX_LOGS = 500;
const BATCH_INTERVAL = 150; // ms，批量合并窗口

let _pendingBatch: LogEntry[] = [];
let _batchTimer: ReturnType<typeof setTimeout> | null = null;

function flushBatch(set: (fn: (s: LogStore) => Partial<LogStore>) => void) {
  if (_pendingBatch.length === 0) return;
  const batch = _pendingBatch;
  _pendingBatch = [];
  _batchTimer = null;
  set((s) => {
    const deduped = dedupAgainstExisting(s.logs, batch);
    if (deduped.length === 0) return s;
    const merged = [...s.logs, ...deduped].slice(-MAX_LOGS);
    return { logs: merged };
  });
}

function dedupAgainstExisting(existing: LogEntry[], incoming: LogEntry[]): LogEntry[] {
  const last = existing[existing.length - 1];
  const lastTime = last ? new Date(last.timestamp).getTime() : 0;
  const result: LogEntry[] = [];
  for (const entry of incoming) {
    // 3 秒内相同 level+message 不重复（与上一条比较）
    const prev = result.length > 0 ? result[result.length - 1] : (result.length === 0 ? last : null);
    if (prev && prev.level === entry.level && prev.message === entry.message) {
      const prevTime = new Date(prev.timestamp).getTime();
      const now = new Date(entry.timestamp).getTime();
      if (now - prevTime < 3000) continue;
    }
    result.push(entry);
  }
  return result;
}

export const useLogStore = create<LogStore>((set) => ({
  logs: [],

  addLog: (entry) => {
    _pendingBatch.push(entry);
    if (!_batchTimer) {
      _batchTimer = setTimeout(() => flushBatch(set), BATCH_INTERVAL);
    }
  },

  addLogs: (entries) => {
    _pendingBatch.push(...entries);
    if (!_batchTimer) {
      _batchTimer = setTimeout(() => flushBatch(set), BATCH_INTERVAL);
    }
  },

  clearLogs: () => {
    _pendingBatch = [];
    if (_batchTimer) {
      clearTimeout(_batchTimer);
      _batchTimer = null;
    }
    set({ logs: [] });
  },

  loadLogs: async (companyId: string) => {
    try {
      const res = await logsApi.list(companyId);
      set({
        logs: res.data.map((l) => ({
          level: l.level,
          message: l.message,
          timestamp: l.created_at || new Date().toISOString(),
          agent_id: l.agent_id || undefined,
          task_id: l.task_id || undefined,
        })),
      });
    } catch {
      // 加载失败时静默忽略
    }
  },
}));
