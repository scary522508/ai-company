import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { vi as vitest } from 'vitest';

const { mockAddLog, mockUpdateTaskFromWS, mockSetWorkflowStage,
        mockAddRunningTask, mockRemoveRunningTask, mockClearAll } = vitest.hoisted(() => ({
  mockAddLog: vi.fn(),
  mockUpdateTaskFromWS: vi.fn(),
  mockSetWorkflowStage: vi.fn(),
  mockAddRunningTask: vi.fn(),
  mockRemoveRunningTask: vi.fn(),
  mockClearAll: vi.fn(),
}));

// Paths relative to the test file (src/hooks/__tests__/)
vi.mock('../../store/logStore', () => {
  const state = { addLog: mockAddLog };
  const fn = (selector?: any) => selector ? selector(state) : state;
  fn.getState = () => state;
  return { useLogStore: fn };
});

vi.mock('../../store/taskStore', () => {
  const state = {
    updateTaskFromWS: mockUpdateTaskFromWS,
    setWorkflowStage: mockSetWorkflowStage,
  };
  const fn = (selector?: any) => selector ? selector(state) : state;
  fn.getState = () => state;
  return { useTaskStore: fn };
});

vi.mock('../../store/executionCache', () => {
  const mockFn = (selector?: any) => {
    const state = {
      addRunningTask: mockAddRunningTask,
      removeRunningTask: mockRemoveRunningTask,
    };
    return selector ? selector(state) : state;
  };
  mockFn.getState = () => ({ clearAll: mockClearAll });
  return { useExecutionCache: mockFn };
});

vi.mock('../../store/companyStore', () => ({
  useCompanyStore: {
    getState: () => ({
      currentCompanyId: 'company_1',
      updateAgentStatus: vi.fn(),
    }),
  },
}));

// Track created WebSocket instances
let lastWs: any = null;
let wsIdCounter = 0;

// Custom mock WebSocket for testing
class TestWebSocket {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;

  id: number;
  readyState = TestWebSocket.OPEN;
  url: string;
  onopen: ((ev: Event) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;

  constructor(url: string) {
    this.id = ++wsIdCounter;
    this.url = url;
    lastWs = this;
    queueMicrotask(() => this.onopen?.(new Event('open')));
  }

  send(_data: string) {}

  close() {
    this.readyState = TestWebSocket.CLOSED;
    this.onclose?.(new CloseEvent('close'));
  }

  simulateMessage(data: object) {
    this.onmessage?.({ data: JSON.stringify(data) });
  }
}

vi.stubGlobal('WebSocket', TestWebSocket);

// Import once at module level (before any tests)
import { useWebSocket } from '../useWebSocket';

describe('useWebSocket', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    lastWs = null;
  });

  it('creates WebSocket connection on mount', async () => {
    renderHook(({ companyId }) => useWebSocket(companyId), {
      initialProps: { companyId: 'company_unique_1' },
    });

    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });

    expect(lastWs).not.toBeNull();
    expect(lastWs.url).toContain('company_unique_1');
  });

  it('does not connect when companyId is null', async () => {
    renderHook(() => useWebSocket(null));

    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });

    expect(lastWs).toBeNull();
  });

  it('handles log:entry events', async () => {
    renderHook(() => useWebSocket('company_log'));

    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });

    act(() => {
      lastWs.simulateMessage({
        event: 'log:entry',
        data: { level: 'info', message: 'Test log', timestamp: 'T1' },
      });
    });

    expect(mockAddLog).toHaveBeenCalledWith({
      level: 'info',
      message: 'Test log',
      timestamp: 'T1',
    });
  });

  it('handles task:updated events', async () => {
    renderHook(() => useWebSocket('company_task'));

    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });

    act(() => {
      lastWs.simulateMessage({
        event: 'task:updated',
        data: { task_id: 'task_1', status: 'running', id: 'task_1' },
      });
    });

    expect(mockUpdateTaskFromWS).toHaveBeenCalled();
  });

  it('handles workflow:stage events', async () => {
    renderHook(() => useWebSocket('company_wf'));

    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });

    act(() => {
      lastWs.simulateMessage({
        event: 'workflow:stage',
        data: { stage: 'analyzing', timestamp: 'T1' },
      });
    });

    expect(mockSetWorkflowStage).toHaveBeenCalledWith('analyzing');
    expect(mockAddLog).toHaveBeenCalled();
  });

  it('handles review:required events', async () => {
    renderHook(() => useWebSocket('company_review'));

    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });

    act(() => {
      lastWs.simulateMessage({
        event: 'review:required',
        data: { review_type: 'analysis_report', timestamp: 'T1' },
      });
    });

    expect(mockAddLog).toHaveBeenCalled();
    const callArgs = mockAddLog.mock.calls[0][0];
    expect(callArgs.level).toBe('warn');
    expect(callArgs.message).toContain('analysis_report');
  });

  it('handles execution:completed events', async () => {
    renderHook(() => useWebSocket('company_exec'));

    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });

    act(() => {
      lastWs.simulateMessage({
        event: 'execution:completed',
        data: { summary: { total_tasks: 5 } },
      });
    });

    expect(mockAddLog).toHaveBeenCalled();
    expect(mockClearAll).toHaveBeenCalled();
  });

  it('handles task:created events', async () => {
    renderHook(() => useWebSocket('company_create'));

    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });

    act(() => {
      lastWs.simulateMessage({
        event: 'task:created',
        data: { id: 'task_new', name: 'New Task', status: 'pending' },
      });
    });

    expect(mockUpdateTaskFromWS).toHaveBeenCalled();
  });

  it('handles task:progress events', async () => {
    renderHook(() => useWebSocket('company_progress'));

    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });

    act(() => {
      lastWs.simulateMessage({
        event: 'task:progress',
        data: { message: 'Building...', timestamp: 'T1' },
      });
    });

    expect(mockAddLog).toHaveBeenCalled();
    const callArgs = mockAddLog.mock.calls[0][0];
    expect(callArgs.message).toBe('Building...');
  });

  it('handles agent:status events', async () => {
    renderHook(() => useWebSocket('company_agent'));

    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });

    act(() => {
      lastWs.simulateMessage({
        event: 'agent:status',
        data: { agent_id: 'agent_12345', status: 'working', timestamp: 'T1' },
      });
    });

    expect(mockAddLog).toHaveBeenCalled();
  });

  it('ignores invalid JSON', async () => {
    renderHook(() => useWebSocket('company_invalid'));

    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });

    act(() => {
      lastWs.onmessage?.({ data: 'invalid json' });
    });

    expect(mockAddLog).not.toHaveBeenCalled();
  });

  it('send method sends data via WebSocket', async () => {
    const sendSpy = vi.fn();
    const origSend = TestWebSocket.prototype.send;
    TestWebSocket.prototype.send = sendSpy;

    const { result } = renderHook(() => useWebSocket('company_send'));

    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });

    act(() => {
      result.current.send('review:submit', { approved: true });
    });

    expect(sendSpy).toHaveBeenCalled();
    const sentData = JSON.parse(sendSpy.mock.calls[0][0]);
    expect(sentData.event).toBe('review:submit');
    expect(sentData.approved).toBe(true);

    TestWebSocket.prototype.send = origSend;
  });
});
