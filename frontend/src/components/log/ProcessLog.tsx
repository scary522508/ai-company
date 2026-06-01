import { useEffect, useRef, useMemo } from 'react';
import { Button, Tooltip } from 'antd';
import { DeleteOutlined } from '@ant-design/icons';
import './ProcessLog.css';

interface LogEntry {
  agent_id?: string;
  task_id?: string;
  level: string;
  message: string;
  timestamp: string;
}

interface ProcessLogProps {
  logs: LogEntry[];
  onClear: () => void;
}

const levelColors: Record<string, string> = {
  info: '#e2e8f0',
  warn: '#fbbf24',
  error: '#f87171',
  debug: '#94a3b8',
};

export default function ProcessLog({ logs, onClear }: ProcessLogProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const isAtBottomRef = useRef(true);

  // 只在日志数量变化时检测滚动位置（不在内容变化时检测）
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
    isAtBottomRef.current = atBottom;
    if (atBottom) {
      el.scrollTop = el.scrollHeight;
    }
  }, [logs.length]);

  const formatTime = (ts: string) => {
    try {
      const d = new Date(ts);
      return d.toLocaleTimeString('zh-CN', { hour12: false });
    } catch {
      return ts;
    }
  };

  // 只渲染最后 200 条，减少 DOM 节点数（数据仍保留 500 条用于搜索等）
  const visibleLogs = useMemo(() => logs.slice(-200), [logs]);

  return (
    <div className="process-log">
      <div className="process-log-header">
        <span style={{ fontWeight: 600, fontSize: 14, color: '#e2e8f0' }}>进程日志</span>
        <Tooltip title="清空日志">
          <Button type="text" size="small" icon={<DeleteOutlined />} onClick={onClear} style={{ color: '#64748b' }} />
        </Tooltip>
      </div>
      <div className="process-log-body" ref={containerRef}>
        {visibleLogs.length === 0 && (
          <div className="process-log-empty">等待日志...</div>
        )}
        {visibleLogs.map((log) => (
          <div key={`${log.timestamp}-${log.level}-${log.message.slice(0, 50)}`} className="process-log-entry" style={{ color: levelColors[log.level] || '#e2e8f0' }}>
            <span className="process-log-time">{formatTime(log.timestamp)}</span>
            {log.agent_id && <span className="process-log-agent">[{log.agent_id.slice(0, 8)}]</span>}
            <span className={`process-log-level level-${log.level}`}>[{log.level.toUpperCase()}]</span>
            <span className="process-log-msg">{log.message}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
