import { useState, useEffect } from 'react';
import { Modal, Descriptions, Tag, Button, Input, message, Space, Spin, Empty } from 'antd';
import { MessageOutlined, ToolOutlined, BugOutlined } from '@ant-design/icons';
import { logsApi, type LogEntry } from '../../api/companies';
import BugLifecycleView from './BugLifecycleView';

interface TaskDetailModalProps {
  open: boolean;
  task: {
    id: string;
    name: string;
    status: string;
    role_key: string;
    description?: string;
    result?: string;
    error_message?: string;
    feedback?: string | null;
    retry_count?: number;
    max_retries?: number;
    task_type?: string;
  } | null;
  companyId?: string | null;
  onClose: () => void;
  onSubmitFeedback?: (taskId: string, feedback: string) => void;
  onReportBug?: (task: NonNullable<TaskDetailModalProps['task']>) => void;
}

const statusLabels: Record<string, string> = {
  pending: '待开始', ready: '就绪', running: '进行中',
  review: '审核中', done: '已完成', failed: '失败',
  cancelled: '已取消', revision_requested: '待修改', superseded: '已取代',
};

function formatTime(iso: string | null) {
  if (!iso) return '';
  const d = new Date(iso);
  return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function LogItem({ log }: { log: LogEntry }) {
  return (
    <div style={{ padding: '6px 8px', borderBottom: '1px solid #f1f5f9', fontSize: 12 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        <ToolOutlined style={{ color: '#6366f1', fontSize: 11 }} />
        <span style={{ color: '#64748b' }}>{formatTime(log.created_at)}</span>
      </div>
      <div style={{ marginTop: 2, wordBreak: 'break-all', lineHeight: 1.5 }}>{log.message}</div>
    </div>
  );
}

export default function TaskDetailModal({ open, task, companyId, onClose, onSubmitFeedback, onReportBug }: TaskDetailModalProps) {
  const [showFeedback, setShowFeedback] = useState(false);
  const [feedbackText, setFeedbackText] = useState('');
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [logsLoading, setLogsLoading] = useState(false);

  // 加载执行日志
  useEffect(() => {
    if (!open || !task || !companyId) {
      setLogs([]);
      return;
    }
    setLogsLoading(true);
    logsApi.list(companyId, { taskId: task.id })
      .then((res) => setLogs(res.data || []))
      .catch(() => setLogs([]))
      .finally(() => setLogsLoading(false));
  }, [open, task?.id, companyId]);

  if (!task) return null;

  const handleSubmitFeedback = () => {
    if (!feedbackText.trim()) {
      message.warning('请输入反馈内容');
      return;
    }
    onSubmitFeedback?.(task.id, feedbackText.trim());
    setShowFeedback(false);
    setFeedbackText('');
  };

  return (
    <Modal
      title={`任务详情 - ${task.name}`}
      open={open}
      onCancel={onClose}
      footer={
        <Space>
          <Button onClick={onClose}>关闭</Button>
          {task.status === 'done' && (
            <Button
              type="primary"
              icon={<MessageOutlined />}
              onClick={() => setShowFeedback(true)}
              style={{ background: '#6366f1', borderColor: '#6366f1' }}
            >
              提交反馈
            </Button>
          )}
          {(task.status === 'done' || task.status === 'failed') && (
            <Button
              icon={<BugOutlined />}
              onClick={() => onReportBug?.(task)}
              danger
            >
              报告 Bug
            </Button>
          )}
        </Space>
      }
      width={600}
      styles={{ body: { maxHeight: 'calc(80vh - 110px)', overflowY: 'auto', padding: '20px 24px' } }}
    >
      <Descriptions column={1} size="small" bordered>
        <Descriptions.Item label="状态">
          <Tag>{statusLabels[task.status] || task.status}</Tag>
        </Descriptions.Item>
        <Descriptions.Item label="角色">{task.role_key}</Descriptions.Item>
        {task.retry_count && task.retry_count > 0 && (
          <Descriptions.Item label="重试次数">{task.retry_count} / {task.max_retries || 2}</Descriptions.Item>
        )}
        <Descriptions.Item label="描述">{task.description || '-'}</Descriptions.Item>
        {task.feedback && (
          <Descriptions.Item label="用户反馈">
            <div style={{ padding: '6px 8px', background: '#f0f0ff', borderRadius: 6, fontSize: 12, wordBreak: 'break-word' }}>
              {task.feedback}
            </div>
          </Descriptions.Item>
        )}
        {task.result && <Descriptions.Item label="结果"><pre style={{ maxHeight: 200, overflow: 'auto', fontSize: 12, wordBreak: 'break-all', whiteSpace: 'pre-wrap' }}>{task.result}</pre></Descriptions.Item>}
        {task.error_message && <Descriptions.Item label="错误"><span style={{ color: 'var(--color-danger)', wordBreak: 'break-word' }}>{task.error_message}</span></Descriptions.Item>}
      </Descriptions>

      {/* Bug 任务生命周期 */}
      {task.task_type === 'bug_fix' && <BugLifecycleView taskId={task.id} />}

      {/* 执行日志区域 */}
      <div style={{ marginTop: 16 }}>
        <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8, display: 'flex', alignItems: 'center', gap: 6 }}>
          <ToolOutlined />
          执行日志
          {logs.length > 0 && <Tag style={{ fontSize: 11 }}>{logs.length} 条</Tag>}
        </div>
        <div style={{
          border: '1px solid var(--border-color, #e2e8f0)',
          borderRadius: 8,
          maxHeight: 240,
          overflowY: 'auto',
          background: 'var(--bg-card, #fafbfc)',
        }}>
          {logsLoading ? (
            <div style={{ padding: 24, textAlign: 'center' }}><Spin size="small" /></div>
          ) : logs.length === 0 ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无执行日志" style={{ padding: 16 }} />
          ) : (
            logs.map((log) => <LogItem key={log.id} log={log} />)
          )}
        </div>
      </div>

      {/* 反馈输入弹窗 */}
      <Modal
        title="提交验收反馈"
        open={showFeedback}
        onOk={handleSubmitFeedback}
        onCancel={() => setShowFeedback(false)}
        okText="提交反馈"
        cancelText="取消"
        width={480}
      >
        <div style={{ marginBottom: 8, fontSize: 13, color: '#64748b' }}>
          提交反馈后，该任务将重新分配给对应角色的 Agent 进行修正。
        </div>
        <Input.TextArea
          value={feedbackText}
          onChange={(e) => setFeedbackText(e.target.value)}
          placeholder="请描述不满意的地方或需要修改的内容..."
          rows={4}
        />
      </Modal>
    </Modal>
  );
}
