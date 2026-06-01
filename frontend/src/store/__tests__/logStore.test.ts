import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { useLogStore } from '../logStore';

describe('logStore', () => {
  beforeEach(() => {
    useLogStore.getState().clearLogs();
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('initializes with empty logs', () => {
    const { logs } = useLogStore.getState();
    expect(logs).toEqual([]);
  });

  it('adds a log entry', async () => {
    useLogStore.getState().addLog({
      agent_id: 'agent_1',
      task_id: 'task_1',
      level: 'info',
      message: 'Test message',
      timestamp: '2026-01-01T00:00:00Z',
    });
    await vi.advanceTimersByTimeAsync(200);
    const { logs } = useLogStore.getState();
    expect(logs).toHaveLength(1);
    expect(logs[0].message).toBe('Test message');
    expect(logs[0].level).toBe('info');
  });

  it('adds multiple log entries', async () => {
    const { addLog } = useLogStore.getState();
    addLog({ level: 'info', message: 'log 1', timestamp: 'T1' });
    addLog({ level: 'warn', message: 'log 2', timestamp: 'T2' });
    addLog({ level: 'error', message: 'log 3', timestamp: 'T3' });
    await vi.advanceTimersByTimeAsync(200);

    expect(useLogStore.getState().logs).toHaveLength(3);
  });

  it('clears all logs', async () => {
    const { addLog, clearLogs } = useLogStore.getState();
    addLog({ level: 'info', message: 'test', timestamp: 'T' });
    addLog({ level: 'warn', message: 'test2', timestamp: 'T2' });
    await vi.advanceTimersByTimeAsync(200);
    clearLogs();
    expect(useLogStore.getState().logs).toEqual([]);
  });

  it('caps logs at ~500 entries', async () => {
    const { addLog } = useLogStore.getState();
    for (let i = 0; i < 600; i++) {
      addLog({ level: 'info', message: `log ${i}`, timestamp: `T${i}` });
    }
    await vi.advanceTimersByTimeAsync(200);
    const { logs } = useLogStore.getState();
    // slice(-500) + append means max 501 entries; the oldest entries are dropped
    expect(logs.length).toBeLessThanOrEqual(501);
    expect(logs.length).toBeGreaterThanOrEqual(500);
    // Latest entry must be present
    expect(logs[logs.length - 1].message).toBe('log 599');
  });

  it('preserves log fields', async () => {
    useLogStore.getState().addLog({
      agent_id: 'agent_1',
      task_id: 'task_1',
      level: 'error',
      message: 'Build failed',
      timestamp: '2026-04-05T12:00:00Z',
    });
    await vi.advanceTimersByTimeAsync(200);
    const log = useLogStore.getState().logs[0];
    expect(log.agent_id).toBe('agent_1');
    expect(log.task_id).toBe('task_1');
    expect(log.level).toBe('error');
    expect(log.message).toBe('Build failed');
    expect(log.timestamp).toBe('2026-04-05T12:00:00Z');
  });
});
