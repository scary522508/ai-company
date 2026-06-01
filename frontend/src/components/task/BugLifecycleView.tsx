import { useEffect, useState } from 'react';
import { Timeline, Tag, Descriptions, Spin } from 'antd';
import {
  ClockCircleOutlined,
  PlayCircleOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  ExclamationCircleOutlined,
} from '@ant-design/icons';
import { tasksApi, type TaskLifecycle } from '../../api/tasks';

interface BugLifecycleViewProps {
  taskId: string;
}

const statusLabels: Record<string, string> = {
  pending: '待执行', running: '执行中', done: '已完成',
  failed: '失败', cancelled: '已取消',
};

const severityColors: Record<string, string> = {
  critical: '#dc2626',
  warning: '#f59e0b',
  info: '#3b82f6',
};

export default function BugLifecycleView({ taskId }: BugLifecycleViewProps) {
  const [lifecycle, setLifecycle] = useState<TaskLifecycle | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!taskId) return;
    setLoading(true);
    tasksApi.getTaskLifecycle(taskId)
      .then((res) => setLifecycle(res.data))
      .catch(() => setLifecycle(null))
      .finally(() => setLoading(false));
  }, [taskId]);

  if (loading) return <Spin size="small" />;
  if (!lifecycle) return null;

  const { task, iterations, duration_ms, cost_usd, parent_task_name, child_bug_tasks = [] } = lifecycle;

  const timelineItems = [
    {
      color: 'blue' as const,
      dot: <ClockCircleOutlined />,
      children: (
        <div>
          <strong>创建</strong>
          <div style={{ fontSize: 12, color: '#64748b' }}>
            {new Date(task.created_at).toLocaleString('zh-CN')}
            {parent_task_name && <span> | 父任务: {parent_task_name}</span>}
          </div>
        </div>
      ),
    },
  ];

  if (task.started_at) {
    timelineItems.push({
      color: 'orange' as const,
      dot: <PlayCircleOutlined />,
      children: (
        <div>
          <strong>开始执行</strong>
          <div style={{ fontSize: 12, color: '#64748b' }}>
            {new Date(task.started_at).toLocaleString('zh-CN')}
            {iterations > 0 && <span> | 迭代次数: {iterations}</span>}
          </div>
        </div>
      ),
    });
  }

  if (task.status === 'done' && task.completed_at) {
    timelineItems.push({
      color: 'green' as const,
      dot: <CheckCircleOutlined />,
      children: (
        <div>
          <strong>完成</strong>
          <div style={{ fontSize: 12, color: '#64748b' }}>
            {new Date(task.completed_at).toLocaleString('zh-CN')}
            {duration_ms != null && <span> | 耗时: {(duration_ms / 1000).toFixed(1)}s</span>}
            {cost_usd != null && <span> | 费用: ${cost_usd.toFixed(4)}</span>}
          </div>
        </div>
      ),
    });
  }

  if (task.status === 'failed') {
    timelineItems.push({
      color: 'red' as const,
      dot: <CloseCircleOutlined />,
      children: (
        <div>
          <strong>失败</strong>
          {task.error_message && (
            <div style={{ fontSize: 12, color: '#dc2626', marginTop: 4, wordBreak: 'break-word' }}>
              {task.error_message}
            </div>
          )}
        </div>
      ),
    });
  }

  if (child_bug_tasks.length > 0) {
    timelineItems.push({
      color: 'purple' as const,
      dot: <ExclamationCircleOutlined />,
      children: (
        <div>
          <strong>衍生 Bug</strong>
          <div style={{ fontSize: 12, color: '#64748b' }}>
            {child_bug_tasks.join(', ')}
          </div>
        </div>
      ),
    });
  }

  const severity = task.open_findings?.[0]?.severity as string | undefined;

  return (
    <div style={{ marginTop: 12 }}>
      <Descriptions column={2} size="small" bordered style={{ marginBottom: 12 }}>
        {severity && (
          <Descriptions.Item label="严重程度">
            <Tag color={severityColors[severity] || '#64748b'}>{severity}</Tag>
          </Descriptions.Item>
        )}
        <Descriptions.Item label="状态">
          <Tag>{statusLabels[task.status] || task.status}</Tag>
        </Descriptions.Item>
      </Descriptions>
      <Timeline items={timelineItems} />
    </div>
  );
}
