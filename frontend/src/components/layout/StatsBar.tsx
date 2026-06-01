import { useEffect, useState, useRef, useMemo } from 'react';
import { Tag, Button, message, Popconfirm } from 'antd';
import {
  ClockCircleOutlined,
  RobotOutlined,
  CheckCircleOutlined,
  DownOutlined,
  StopOutlined,
  WarningOutlined,
  FieldTimeOutlined,
  ThunderboltOutlined,
  DashboardOutlined,
} from '@ant-design/icons';
import { useExecutionCache } from '../../store/executionCache';
import { useTimingStore } from '../../store/timingStore';
import { useTokenStore, type TokenStats, type ProfileStats, mergeProfileStats } from '../../store/tokenStore';

interface Agent {
  id: string;
  role_key?: string;
  display_name?: string;
  status: string;
  current_task_id?: string | null;
  instance_index?: number;
}

interface Task {
  id: string;
  name: string;
  status: string;
  role_key?: string;
  assigned_agent_id?: string | null;
}

interface StatsBarProps {
  agents: Agent[];
  tasks: Task[];
  projectCreatedAt?: string;
  stage?: string;
  onPollAgents?: () => void;
  onCancelWorkflow?: () => Promise<void>;
}

const ROLE_COLORS: Record<string, string> = {
  product_manager: '#ec4899',
  architect: '#6366f1',
  backend_dev: '#0ea5e9',
  frontend_dev: '#10b981',
  qa_engineer: '#f59e0b',
  devops_writer: '#64748b',
};

const NODE_LABELS: Record<string, string> = {
  planner: '需求分析',
  decomposer: '任务拆解',
  team_builder: '团队组建',
  dispatcher: '任务调度',
  executor: '代码执行',
  checker: '结果检查',
};

function getNodeLabel(node: string): string {
  if (NODE_LABELS[node]) return NODE_LABELS[node];
  // executor/任务名 → 代码执行:任务名
  if (node.startsWith('executor/')) {
    const taskName = node.slice('executor/'.length);
    return `代码执行: ${taskName}`;
  }
  if (node.startsWith('checker/')) {
    const taskName = node.slice('checker/'.length);
    return `结果检查: ${taskName}`;
  }
  if (node.startsWith('planner/')) {
    return `需求分析: ${node.slice('planner/'.length)}`;
  }
  if (node.startsWith('decomposer/')) {
    return `任务拆解: ${node.slice('decomposer/'.length)}`;
  }
  return node;
}

const SPAN_LABELS: Record<string, string> = {
  'llm.generate': 'LLM Token 生成',
  'llm.ttfb': 'API 首 Token (TTFB)',
  'db.query': '数据库查询',
  'db.get_role': 'DB 读取角色',
  'db.get_task': 'DB 读取任务',
  'db.commit': 'DB 提交',
  'file_write': '文件写入',
  'file_edit': '文件编辑',
  'file_read': '文件读取',
  'db.update': 'DB 更新',
  'db.execute': 'DB 执行',
};

function getSpanLabel(name: string): string {
  return SPAN_LABELS[name] || name;
}

function formatDuration(ms: number): string {
  const totalSec = Math.floor(ms / 1000);
  const h = Math.floor(totalSec / 3600);
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
}

function formatTokenCount(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return String(n);
}

const taskStatusMap: Record<string, { color: string; label: string }> = {
  pending: { color: 'default', label: '待开始' },
  running: { color: 'processing', label: '进行中' },
  done: { color: 'success', label: '已完成' },
  failed: { color: 'error', label: '失败' },
  cancelled: { color: 'warning', label: '已取消' },
};

export default function StatsBar({ agents, tasks, projectCreatedAt, stage, onPollAgents, onCancelWorkflow }: StatsBarProps) {
  const [runtime, setRuntime] = useState(0);
  const [openPanel, setOpenPanel] = useState<'agent' | 'task' | 'timing' | 'tokens' | 'profile' | null>(null);
  const [expandedNode, setExpandedNode] = useState<string | null>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const { runningTasks, clearAll, cleanupStale, staleCount } = useExecutionCache();
  const { liveEvents: timingLiveEvents, persistedStats: persistedTimingStats, nodeProfiles } = useTimingStore();
  const { liveEvents: tokenLiveEvents, persistedStats: persistedTokenStats, persistedProfile, liveProfile } = useTokenStore();

  // Timer
  useEffect(() => {
    const start = projectCreatedAt ? new Date(projectCreatedAt).getTime() : Date.now();
    const timer = setInterval(() => setRuntime(Date.now() - start), 10000);
    return () => clearInterval(timer);
  }, [projectCreatedAt]);

  // 页面加载时清理超时1小时的残留缓存
  useEffect(() => {
    const cleaned = cleanupStale(3600 * 1000);
    if (cleaned > 0) {
      message.warning(`已清理 ${cleaned} 个超时任务记录`);
    }
  }, [cleanupStale]);

  // 中断全部
  const handleForceStop = async () => {
    try {
      if (onCancelWorkflow) {
        await onCancelWorkflow();
      }
      clearAll();
      message.success('已中断所有执行并清理本地缓存');
    } catch {
      // 后端可能已死，仍清理本地缓存
      clearAll();
      message.warning('后端中断失败，已清理本地缓存，刷新页面查看最新状态');
    }
  };

  // Poll agents during active stages
  useEffect(() => {
    const active = ['executing', 'decomposing', 'analyzing', 'approved', 'decomposed', 'conflict_review'].includes(stage || '');
    if (active) {
      const poll = setInterval(() => onPollAgents?.(), 5000);
      return () => clearInterval(poll);
    }
  }, [stage, onPollAgents]);

  // Click outside to close
  useEffect(() => {
    if (!openPanel) return;
    const handler = (e: MouseEvent) => {
      if (panelRef.current && !panelRef.current.contains(e.target as Node)) {
        setOpenPanel(null);
      }
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [openPanel]);

  const onlineAgents = agents.filter((a) => a.status !== 'offline');
  const runningTaskCount = tasks.filter((t) => t.status === 'running').length;
  const agentOnlineCount = Math.max(onlineAgents.length, runningTaskCount);
  const doneTasks = tasks.filter((t) => t.status === 'done').length;
  const totalTasks = tasks.length;

  // Build a map: agent_id -> task info
  const taskMap = new Map<string, Task>();
  for (const t of tasks) {
    if (t.assigned_agent_id && t.status === 'running') {
      taskMap.set(t.assigned_agent_id, t);
    }
  }

  // Compute live timing totals from events
  const liveNodeTotals = useMemo(() => {
    const totals: Record<string, number> = {};
    for (const evt of timingLiveEvents) {
      totals[evt.node] = (totals[evt.node] || 0) + evt.duration_ms;
    }
    return totals;
  }, [timingLiveEvents]);

  const liveTotal = useMemo(() => Object.values(liveNodeTotals).reduce((a, b) => a + b, 0), [liveNodeTotals]);

  // Timing stats: merge persisted (DB) with live (WS) events
  const displayStats = useMemo(() => {
    const base = persistedTimingStats || { nodes: {}, total_ms: 0 };
    const merged = { ...base.nodes };
    for (const [node, ms] of Object.entries(liveNodeTotals)) {
      merged[node] = (merged[node] || 0) + ms;
    }
    return { nodes: merged, total_ms: base.total_ms + liveTotal };
  }, [persistedTimingStats, liveNodeTotals, liveTotal]);
  const hasTiming = Object.keys(displayStats.nodes).length > 0;

  // Token stats: merge persisted (DB) with live (WS) events
  const displayTokenStats = useMemo(() => {
    // Start from persisted baseline
    const base: TokenStats = persistedTokenStats || {
      nodes: {},
      total_tokens: 0,
      total_input_tokens: 0,
      total_output_tokens: 0,
      total_llm_calls: 0,
    };
    // Merge live events on top (live data is more recent)
    const merged = { ...base.nodes };
    let totalTokens = base.total_tokens;
    let totalInput = base.total_input_tokens;
    let totalOutput = base.total_output_tokens;
    let totalCalls = base.total_llm_calls;
    for (const evt of tokenLiveEvents) {
      const existing = merged[evt.node];
      if (existing) {
        merged[evt.node] = {
          input_tokens: existing.input_tokens + evt.input_tokens,
          output_tokens: existing.output_tokens + evt.output_tokens,
          total_tokens: existing.total_tokens + evt.total_tokens,
          llm_calls: existing.llm_calls + 1,
        };
      } else {
        merged[evt.node] = {
          input_tokens: evt.input_tokens,
          output_tokens: evt.output_tokens,
          total_tokens: evt.total_tokens,
          llm_calls: 1,
        };
      }
      totalTokens += evt.total_tokens;
      totalInput += evt.input_tokens;
      totalOutput += evt.output_tokens;
      totalCalls += 1;
    }
    return { nodes: merged, total_tokens: totalTokens, total_input_tokens: totalInput, total_output_tokens: totalOutput, total_llm_calls: totalCalls };
  }, [persistedTokenStats, tokenLiveEvents]);
  const hasTokens = displayTokenStats.total_tokens > 0;

  // Profile stats: merge persisted (DB) with live (WS) snapshots
  const displayProfile = useMemo(() => {
    if (!liveProfile && !persistedProfile) return null;
    return mergeProfileStats(persistedProfile, liveProfile);
  }, [persistedProfile, liveProfile]);
  const hasProfile = !!(displayProfile && Object.keys(displayProfile.spans).length > 0);

  return (
    <div style={styles.container}>
      {/* Runtime */}
      <div style={styles.item}>
        <ClockCircleOutlined style={{ color: '#64748b', fontSize: 14 }} />
        <span style={styles.label}>运行:</span>
        <strong style={styles.value}>{formatDuration(runtime)}</strong>
      </div>

      {/* Agent Online */}
      <div style={styles.clickable} onClick={() => setOpenPanel(openPanel === 'agent' ? null : 'agent')}>
        <RobotOutlined style={{ color: '#6366f1', fontSize: 14 }} />
        <span style={styles.label}>Agent在线:</span>
        <strong style={styles.value}>{agentOnlineCount}</strong>
        <DownOutlined style={{ fontSize: 10, marginLeft: 4, transition: 'transform 0.2s', transform: openPanel === 'agent' ? 'rotate(180deg)' : 'rotate(0)' }} />
      </div>

      {/* Task Progress */}
      <div style={styles.clickable} onClick={() => setOpenPanel(openPanel === 'task' ? null : 'task')}>
        <CheckCircleOutlined style={{ color: '#10b981', fontSize: 14 }} />
        <span style={styles.label}>任务进度:</span>
        <strong style={styles.value}>{doneTasks}/{totalTasks}</strong>
        <DownOutlined style={{ fontSize: 10, marginLeft: 4, transition: 'transform 0.2s', transform: openPanel === 'task' ? 'rotate(180deg)' : 'rotate(0)' }} />
      </div>

      {/* Node Timing */}
      {hasTiming && (
        <div style={styles.clickable} onClick={() => setOpenPanel(openPanel === 'timing' ? null : 'timing')}>
          <FieldTimeOutlined style={{ color: '#f59e0b', fontSize: 14 }} />
          <span style={styles.label}>节点耗时:</span>
          <strong style={styles.value}>{formatDuration(displayStats.total_ms)}</strong>
          <DownOutlined style={{ fontSize: 10, marginLeft: 4, transition: 'transform 0.2s', transform: openPanel === 'timing' ? 'rotate(180deg)' : 'rotate(0)' }} />
        </div>
      )}

      {/* Token Usage */}
      {hasTokens && (
        <div style={styles.clickable} onClick={() => setOpenPanel(openPanel === 'tokens' ? null : 'tokens')}>
          <ThunderboltOutlined style={{ color: '#8b5cf6', fontSize: 14 }} />
          <span style={styles.label}>Token:</span>
          <strong style={styles.value}>{formatTokenCount(displayTokenStats.total_tokens)}</strong>
          <DownOutlined style={{ fontSize: 10, marginLeft: 4, transition: 'transform 0.2s', transform: openPanel === 'tokens' ? 'rotate(180deg)' : 'rotate(0)' }} />
        </div>
      )}

      {/* Code Profiler */}
      {hasProfile && (
        <div style={styles.clickable} onClick={() => setOpenPanel(openPanel === 'profile' ? null : 'profile')}>
          <DashboardOutlined style={{ color: '#0ea5e9', fontSize: 14 }} />
          <span style={styles.label}>剖析:</span>
          <strong style={styles.value}>{formatDuration(displayProfile.total_ms)}</strong>
          <DownOutlined style={{ fontSize: 10, marginLeft: 4, transition: 'transform 0.2s', transform: openPanel === 'profile' ? 'rotate(180deg)' : 'rotate(0)' }} />
        </div>
      )}

      {/* Force stop button - show when there are cached running tasks or workflow is in active stage */}
      {(runningTasks.length > 0 || ['executing', 'decomposing', 'analyzing'].includes(stage || '')) && (
        <Popconfirm
          title="确认中断全部执行？"
          description="将停止所有正在执行的任务并清理本地缓存"
          onConfirm={handleForceStop}
          okText="确认中断"
          cancelText="取消"
          okButtonProps={{ danger: true }}
        >
          <Button
            type="text"
            danger
            size="small"
            icon={<StopOutlined />}
            style={{ fontSize: 13 }}
          >
            中断全部
          </Button>
        </Popconfirm>
      )}

      {/* Stale cache warning */}
      {staleCount() > 0 && (
        <span style={{ fontSize: 11, color: '#f59e0b' }} title="存在上次未清理的执行记录">
          <WarningOutlined /> {staleCount()} 条残留
        </span>
      )}

      {/* Dropdown panel */}
      {openPanel && (
        <div ref={panelRef} style={styles.dropdown}>
          <div style={styles.dropdownHeader}>
            {openPanel === 'agent' && '在线 Agent 列表'}
            {openPanel === 'task' && '任务执行详情'}
            {openPanel === 'timing' && '节点耗时统计'}
            {openPanel === 'tokens' && 'Token 消耗统计'}
            {openPanel === 'profile' && '代码级性能剖析'}
          </div>
          <div style={styles.dropdownBody}>
            {openPanel === 'agent' && (
              onlineAgents.length === 0 && runningTaskCount === 0
                ? <div style={styles.empty}>暂无在线 Agent</div>
                : onlineAgents.length > 0
                  ? onlineAgents.map((agent) => {
                    const task = taskMap.get(agent.id);
                    const roleColor = ROLE_COLORS[agent.role_key || ''] || '#64748b';
                    return (
                      <div key={agent.id} style={styles.agentRow}>
                        <div style={{ ...styles.avatar, background: roleColor + '1a', color: roleColor }}>
                          <RobotOutlined />
                        </div>
                        <div style={styles.rowInfo}>
                          <div style={styles.rowName}>{agent.display_name || agent.role_key} #{agent.instance_index || ''}</div>
                          <div style={styles.rowSub}>{task ? task.name : '空闲等待中'}</div>
                        </div>
                        <Tag color={task ? 'processing' : 'default'} bordered={false} style={{ fontSize: 11 }}>
                          {task ? '执行中' : '空闲'}
                        </Tag>
                      </div>
                    );
                  })
                  : tasks.filter((t) => t.status === 'running').map((task) => {
                    const roleColor = ROLE_COLORS[task.role_key || ''] || '#64748b';
                    return (
                      <div key={task.id} style={styles.agentRow}>
                        <div style={{ ...styles.avatar, background: roleColor + '1a', color: roleColor }}>
                          <RobotOutlined />
                        </div>
                        <div style={styles.rowInfo}>
                          <div style={styles.rowName}>{task.name}</div>
                          <div style={styles.rowSub}>{task.role_key || ''}</div>
                        </div>
                        <Tag color="processing" bordered={false} style={{ fontSize: 11 }}>执行中</Tag>
                      </div>
                    );
                  })
            )}
            {openPanel === 'task' && (
              totalTasks === 0
                ? <div style={styles.empty}>暂无任务</div>
                : [...tasks].sort((a, b) => {
                    const p: Record<string, number> = { running: 0, review: 1, revision_requested: 2, pending: 3, ready: 4, done: 10, failed: 11, cancelled: 12, superseded: 13 };
                    const pa = p[a.status] ?? 5, pb = p[b.status] ?? 5;
                    return pa !== pb ? pa - pb : 0;
                  }).map((task) => {
                    const info = taskStatusMap[task.status] || { color: 'default', label: task.status };
                    return (
                      <div key={task.id} style={styles.taskRow}>
                        <div style={styles.rowInfo}>
                          <div style={styles.rowName}>{task.name}</div>
                          <div style={styles.rowSub}>岗位: {task.role_key || '-'}</div>
                        </div>
                        <Tag color={info.color} bordered={false} style={{ fontSize: 11 }}>{info.label}</Tag>
                      </div>
                    );
                  })
            )}
            {openPanel === 'timing' && (
              !hasTiming
                ? <div style={styles.empty}>暂无耗时数据</div>
                : Object.entries(displayStats.nodes)
                    .sort(([, a], [, b]) => b - a)
                    .map(([node, ms]) => {
                      const pct = displayStats.total_ms > 0 ? (ms / displayStats.total_ms * 100) : 0;
                      const barColor = pct > 50 ? '#ef4444' : pct > 25 ? '#f59e0b' : '#10b981';
                      const profiles = nodeProfiles[node];
                      const hasProfiles = profiles && Object.keys(profiles).length > 0;
                      return (
                        <div key={node}>
                          <div
                            style={{
                              ...styles.timingRow,
                              cursor: hasProfiles ? 'pointer' : 'default',
                            }}
                            onClick={() => hasProfiles ? setExpandedNode(expandedNode === node ? null : node) : undefined}
                          >
                            <div style={styles.rowInfo}>
                              <div style={styles.rowName}>
                                {getNodeLabel(node)}
                                {hasProfiles && (
                                  <span style={{
                                    fontSize: 10, color: '#94a3b8', marginLeft: 6,
                                    transition: 'transform 0.2s',
                                    display: 'inline-block',
                                    transform: expandedNode === node ? 'rotate(90deg)' : 'rotate(0deg)',
                                  }}>▶</span>
                                )}
                              </div>
                              <div style={styles.rowSub}>
                                <div style={{
                                  height: 4, borderRadius: 2,
                                  background: '#e2e8f0', marginTop: 4, width: '100%',
                                }}>
                                  <div style={{
                                    height: 4, borderRadius: 2,
                                    background: barColor,
                                    width: `${pct}%`,
                                    transition: 'width 0.3s',
                                  }} />
                                </div>
                              </div>
                            </div>
                            <span style={{ fontSize: 12, color: '#64748b', whiteSpace: 'nowrap', flexShrink: 0 }}>
                              {formatDuration(ms)} ({pct.toFixed(1)}%)
                            </span>
                          </div>
                          {expandedNode === node && hasProfiles && (
                            <div style={{ marginLeft: 20, borderLeft: '2px solid #e2e8f0', paddingLeft: 12, marginBottom: 4 }}>
                              {Object.entries(profiles)
                                .sort(([, a], [, b]) => b.total_ms - a.total_ms)
                                .map(([spanName, span]) => (
                                  <div key={spanName} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '3px 0', fontSize: 12, color: '#475569' }}>
                                    <span>{getSpanLabel(spanName)}</span>
                                    <span style={{ color: '#94a3b8', fontSize: 11 }}>
                                      {span.calls}次 · {formatDuration(span.total_ms)}{span.avg_ms > 0 ? ` · 均${span.avg_ms}ms` : ''}
                                    </span>
                                  </div>
                                ))}
                            </div>
                          )}
                        </div>
                      );
                    })
            )}
            {openPanel === 'tokens' && (
              !hasTokens
                ? <div style={styles.empty}>暂无 Token 消耗数据</div>
                : Object.entries(displayTokenStats.nodes)
                    .sort(([, a], [, b]) => b.total_tokens - a.total_tokens)
                    .map(([node, stats]) => {
                      const pct = displayTokenStats.total_tokens > 0
                        ? (stats.total_tokens / displayTokenStats.total_tokens * 100) : 0;
                      const barColor = pct > 50 ? '#ef4444' : pct > 25 ? '#f59e0b' : '#8b5cf6';
                      const label = getNodeLabel(node);
                      return (
                        <div key={node} style={styles.timingRow}>
                          <div style={styles.rowInfo}>
                            <div style={styles.rowName}>{label}</div>
                            <div style={styles.rowSub}>
                              <div style={{ height: 4, borderRadius: 2, background: '#e2e8f0', marginTop: 4, width: '100%' }}>
                                <div style={{ height: 4, borderRadius: 2, background: barColor, width: `${pct}%`, transition: 'width 0.3s' }} />
                              </div>
                            </div>
                          </div>
                          <div style={{ fontSize: 11, color: '#64748b', whiteSpace: 'nowrap', flexShrink: 0, textAlign: 'right' }}>
                            <div>{formatTokenCount(stats.total_tokens)} ({pct.toFixed(1)}%)</div>
                            <div>in: {formatTokenCount(stats.input_tokens)} / out: {formatTokenCount(stats.output_tokens)}</div>
                            <div>{stats.llm_calls} calls</div>
                          </div>
                        </div>
                      );
                    })
            )}
            {openPanel === 'profile' && (
              !hasProfile
                ? <div style={styles.empty}>暂无剖析数据</div>
                : Object.entries(displayProfile.spans)
                    .map(([name, span]) => {
                      const pct = displayProfile.total_ms > 0
                        ? (span.total_ms / displayProfile.total_ms * 100) : 0;
                      const barColor = pct > 50 ? '#ef4444' : pct > 25 ? '#f59e0b' : '#0ea5e9';
                      const label = name === 'llm.ttfb' ? 'API 首Token(TTFB)'
                        : name === 'llm.generate' ? 'API Token生成'
                        : name;
                      return (
                        <div key={name} style={styles.timingRow}>
                          <div style={styles.rowInfo}>
                            <div style={styles.rowName} title={name}>{label}</div>
                            <div style={styles.rowSub}>
                              <div style={{ height: 4, borderRadius: 2, background: '#e2e8f0', marginTop: 4, width: '100%' }}>
                                <div style={{ height: 4, borderRadius: 2, background: barColor, width: `${pct}%`, transition: 'width 0.3s' }} />
                              </div>
                            </div>
                          </div>
                          <div style={{ fontSize: 11, color: '#64748b', whiteSpace: 'nowrap', flexShrink: 0, textAlign: 'right' }}>
                            <div>{formatDuration(span.total_ms)} ({pct.toFixed(1)}%)</div>
                            <div>{span.calls}x &middot; avg {formatDuration(span.avg_ms)}</div>
                            <div>min {formatDuration(span.min_ms)} / max {formatDuration(span.max_ms)}</div>
                          </div>
                        </div>
                      );
                    })
            )}
          </div>
        </div>
      )}
    </div>
  );
}

const styles: Record<string, React.CSSProperties> = {
  container: {
    display: 'flex',
    alignItems: 'center',
    gap: 24,
    background: 'var(--bg-card, #fff)',
    padding: '6px 20px',
    borderBottom: '1px solid var(--border-color, #e2e8f0)',
    position: 'relative',
    flexShrink: 0,
    fontSize: 13,
  },
  item: {
    display: 'flex',
    alignItems: 'center',
    gap: 6,
    color: '#334155',
  },
  clickable: {
    display: 'flex',
    alignItems: 'center',
    gap: 6,
    color: '#334155',
    cursor: 'pointer',
    padding: '2px 0',
    userSelect: 'none',
  },
  label: { color: '#64748b' },
  value: { color: '#1e293b' },
  dropdown: {
    position: 'absolute',
    top: '100%',
    left: '50%',
    transform: 'translateX(-50%)',
    background: 'var(--bg-card, #fff)',
    borderRadius: 12,
    boxShadow: '0 8px 24px rgba(0,0,0,0.12)',
    zIndex: 100,
    minWidth: 320,
    maxWidth: 460,
    maxHeight: 360,
    display: 'flex',
    flexDirection: 'column',
    overflow: 'hidden',
    border: '1px solid var(--border-color, #e2e8f0)',
  },
  dropdownHeader: {
    padding: '10px 14px 6px',
    fontSize: 12,
    fontWeight: 600,
    color: '#64748b',
    borderBottom: '1px solid var(--border-color, #f1f5f9)',
    flexShrink: 0,
  },
  dropdownBody: {
    overflowY: 'auto',
    flex: 1,
    padding: 6,
  },
  agentRow: {
    display: 'flex',
    alignItems: 'center',
    gap: 10,
    padding: '8px 8px',
    borderRadius: 8,
    transition: 'background 0.15s',
    cursor: 'default',
  },
  taskRow: {
    display: 'flex',
    alignItems: 'center',
    gap: 10,
    padding: '8px 8px',
    borderRadius: 8,
    transition: 'background 0.15s',
    cursor: 'default',
  },
  timingRow: {
    display: 'flex',
    alignItems: 'center',
    gap: 12,
    padding: '8px 8px',
    borderRadius: 8,
    cursor: 'default',
  },
  avatar: {
    width: 32,
    height: 32,
    borderRadius: '50%',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    fontSize: 14,
    flexShrink: 0,
  },
  rowInfo: { flex: 1, minWidth: 0 },
  rowName: { fontSize: 13, fontWeight: 500, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' },
  rowSub: { fontSize: 11, color: '#94a3b8', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' },
  empty: { padding: 24, textAlign: 'center', color: '#94a3b8', fontSize: 13 },
};
