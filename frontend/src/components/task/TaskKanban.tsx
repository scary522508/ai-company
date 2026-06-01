import TaskItemCard from './TaskItemCard';
import { BugOutlined } from '@ant-design/icons';

interface TaskData {
  id: string;
  name: string;
  status: string;
  role_key: string;
  description?: string | null;
  assigned_agent_id?: string;
  feedback?: string | null;
  retry_count?: number;
  max_retries?: number;
  task_type?: string;
}

interface TaskKanbanProps {
  tasks: TaskData[];
  onTaskClick?: (task: TaskData) => void;
  onCancelTask?: (taskId: string) => void;
  onResetTask?: (taskId: string) => void;
  onTaskFeedback?: (taskId: string) => void;
}

const statusMap: Record<string, { color: string; label: string }> = {
  pending: { color: '#dc2626', label: '待开始' },
  ready: { color: '#3b82f6', label: '就绪' },
  running: { color: '#f59e0b', label: '进行中' },
  review: { color: '#8b5cf6', label: '审核中' },
  done: { color: '#059669', label: '已完成' },
  failed: { color: '#dc2626', label: '失败' },
  cancelled: { color: '#94a3b8', label: '已取消' },
  revision_requested: { color: '#6366f1', label: '待修改' },
  superseded: { color: '#94a3b8', label: '已取代' },
};

const statusSortPriority: Record<string, number> = {
  running: 0,
  review: 1,
  revision_requested: 2,
  pending: 3,
  ready: 4,
  done: 10,
  failed: 11,
  cancelled: 12,
  superseded: 13,
};

export default function TaskKanban({ tasks, onTaskClick, onCancelTask, onResetTask, onTaskFeedback }: TaskKanbanProps) {
  const sortedTasks = [...tasks].sort((a, b) => {
    const pa = statusSortPriority[a.status] ?? 5;
    const pb = statusSortPriority[b.status] ?? 5;
    if (pa !== pb) return pa - pb;
    return 0;
  });

  return (
    <div>
      <div style={{ marginBottom: 12, fontWeight: 600, fontSize: 15 }}>任务看板</div>
      <div style={{ maxHeight: 320, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 8 }}>
        {tasks.length === 0 && (
          <div style={{ textAlign: 'center', color: '#94a3b8', padding: '24px 0', fontSize: 13 }}>
            暂无任务，请先提交项目需求
          </div>
        )}
        {sortedTasks.map((task) => {
          const s = statusMap[task.status] || statusMap.pending;
          const isBug = task.task_type === 'bug_fix' || task.name.startsWith('[Bug修复]');
          return (
            <div key={task.id} style={{ position: 'relative' }}>
              {isBug && (
                <BugOutlined style={{
                  position: 'absolute', top: 8, right: 8, fontSize: 12, color: '#dc2626', zIndex: 1,
                }} />
              )}
              <TaskItemCard
                id={task.id}
                name={task.name}
                status={task.status}
                statusLabel={s.label}
                statusColor={s.color}
                roleKey={task.role_key}
                feedback={task.feedback}
                retryCount={task.retry_count}
                onClick={() => onTaskClick?.(task)}
                onCancel={onCancelTask}
                onReset={onResetTask}
                onFeedback={onTaskFeedback}
              />
            </div>
          );
        })}
      </div>
    </div>
  );
}
