import { useEffect, useRef, useCallback } from 'react';
import { useLogStore } from '../store/logStore';
import { useTaskStore } from '../store/taskStore';
import { useTimingStore } from '../store/timingStore';
import { useTokenStore } from '../store/tokenStore';
import { useExecutionCache } from '../store/executionCache';
import { useBugStore } from '../store/bugStore';

// 全局单例：确保同一个 company 只有一个 WebSocket 连接
let globalWs: WebSocket | null = null;
let globalCompanyId: string | null = null;
let globalReconnectTimer: ReturnType<typeof setTimeout> | null = null;
let globalRetryCount = 0;
const MAX_RECONNECT_DELAY = 30000;

function _disconnect() {
  if (globalReconnectTimer) {
    clearTimeout(globalReconnectTimer);
    globalReconnectTimer = null;
  }
  if (globalWs) {
    globalWs.onclose = null; // 防止触发重连
    globalWs.close();
    globalWs = null;
  }
}

function _connect(companyId: string) {
  _disconnect();

  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const ws = new WebSocket(`${protocol}//${window.location.host}/ws/companies/${companyId}`);
  globalWs = ws;
  globalCompanyId = companyId;

  ws.onopen = () => {
    globalRetryCount = 0;
    console.log('[WS] connected');
  };

  ws.onmessage = (event) => {
    try {
      const msg = JSON.parse(event.data);
      const { event: type, data } = msg;

      switch (type) {
        case 'log:entry':
          useLogStore.getState().addLog(data);
          break;
        case 'task:updated':
          useTaskStore.getState().updateTaskFromWS(data);
          if (data.status === 'running' && data.id) {
            useExecutionCache.getState().addRunningTask({
              taskId: data.id,
              projectId: data.company_id || '',
              taskName: data.name || '',
              assignedAgentId: data.assigned_agent_id,
              agentName: '',
              startedAt: Date.now(),
            });
          }
          if ((data.status === 'done' || data.status === 'failed' || data.status === 'cancelled') && data.id) {
            useExecutionCache.getState().removeRunningTask(data.id);
          }
          break;
        case 'task:created':
          useTaskStore.getState().updateTaskFromWS(data);
          break;
        case 'task:progress':
          useLogStore.getState().addLog({ level: 'info', message: data.message, timestamp: data.timestamp });
          break;
        case 'workflow:stage':
          useTaskStore.getState().setWorkflowStage(data.stage);
          useLogStore.getState().addLog({ level: 'info', message: `工作流阶段: ${data.stage}`, timestamp: data.timestamp });
          break;
        case 'agent:status':
          useLogStore.getState().addLog({ level: 'info', message: `Agent ${data.agent_id?.slice(0, 8)} 状态: ${data.status}`, timestamp: data.timestamp });
          useCompanyStore.getState().updateAgentStatus(data.agent_id, data.status, data.current_task_id ?? null, data.progress);
          break;
        case 'review:required':
          useLogStore.getState().addLog({ level: 'warn', message: `等待审核: ${data.review_type}`, timestamp: data.timestamp });
          break;
        case 'execution:completed':
          useLogStore.getState().addLog({ level: 'info', message: '项目执行完成', timestamp: data.timestamp });
          useExecutionCache.getState().clearAll();
          break;
        case 'workflow:node_timing':
          useTimingStore.getState().addNodeTiming(data);
          break;
        case 'workflow:node_profile':
          useTimingStore.getState().addNodeProfile(data.node, data.spans);
          break;
        case 'workflow:node_token_usage':
          useTokenStore.getState().addNodeTokenUsage(data);
          break;
        case 'workflow:profile_snapshot':
          useTokenStore.getState().setLiveProfile(data);
          break;
        case 'bug:created':
          useBugStore.getState().addBugTaskFromWS(data);
          useTaskStore.getState().updateTaskFromWS({ ...data, task_id: data.id });
          break;
      }
    } catch {
      // ignore parse errors
    }
  };

  ws.onclose = () => {
    if (globalCompanyId === companyId) {
      const delay = Math.min(3000 * Math.pow(1.5, globalRetryCount), MAX_RECONNECT_DELAY);
      globalRetryCount += 1;
      console.log(`[WS] disconnected, reconnecting in ${Math.round(delay / 1000)}s...`);
      globalReconnectTimer = setTimeout(() => _connect(companyId), delay);
    }
  };

  ws.onerror = () => {
    ws.close();
  };
}

export function useWebSocket(companyId: string | null) {
  // 本轮 render 中是否已连接
  const connectedRef = useRef(false);

  useEffect(() => {
    if (!companyId) {
      _disconnect();
      globalCompanyId = null;
      return;
    }

    // 如果全局已经是同一个 company，不重复连接
    if (globalCompanyId === companyId && globalWs && globalWs.readyState === WebSocket.OPEN) {
      return;
    }

    globalRetryCount = 0;
    _connect(companyId);
    connectedRef.current = true;

    return () => {
      // 组件卸载时不主动断开（其他组件可能还需要）
      // 只在 companyId 变化时由上面的逻辑处理
    };
  }, [companyId]);

  const send = useCallback((event: string, data: Record<string, unknown>) => {
    globalWs?.send(JSON.stringify({ event, ...data }));
  }, []);

  return { send };
}

// 延迟 import 避免循环依赖
import { useCompanyStore } from '../store/companyStore';
