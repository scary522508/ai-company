import { Card, Tag, Button, Popconfirm } from 'antd';
import { StopOutlined, RedoOutlined, MessageOutlined } from '@ant-design/icons';

interface TaskItemCardProps {
  id: string;
  name: string;
  status: string;
  statusLabel: string;
  statusColor: string;
  roleKey: string;
  feedback?: string | null;
  retryCount?: number;
  onClick?: () => void;
  onCancel?: (taskId: string) => void;
  onReset?: (taskId: string) => void;
  onFeedback?: (taskId: string) => void;
}

const roleLabels: Record<string, string> = {
  product_manager: '产品经理',
  architect: '架构师',
  backend_dev: '后端',
  frontend_dev: '前端',
  qa_engineer: '测试',
  devops_writer: '运维',
};

export default function TaskItemCard({
  id, name, status, statusLabel, statusColor, roleKey,
  feedback, retryCount, onClick, onCancel, onReset, onFeedback,
}: TaskItemCardProps) {
  return (
    <Card
      size="small"
      style={{ borderRadius: 10, cursor: onClick ? 'pointer' : 'default' }}
      hoverable={!!onClick}
      onClick={onClick}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <div style={{ fontWeight: 500, fontSize: 13 }}>{name}</div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          {(status === 'pending' || status === 'running') && onCancel && (
            <Popconfirm
              title="确定取消此任务？"
              onConfirm={(e) => { e?.stopPropagation(); onCancel(id); }}
              onCancel={(e) => e?.stopPropagation()}
              okText="确定"
              cancelText="取消"
            >
              <Button
                type="text"
                size="small"
                icon={<StopOutlined />}
                danger
                onClick={(e) => e.stopPropagation()}
              />
            </Popconfirm>
          )}
          {(status === 'cancelled' || status === 'failed') && onReset && (
            <Button
              type="text"
              size="small"
              icon={<RedoOutlined />}
              style={{ color: '#059669' }}
              onClick={(e) => { e.stopPropagation(); onReset(id); }}
            />
          )}
          {status === 'done' && onFeedback && (
            <Button
              type="text"
              size="small"
              icon={<MessageOutlined />}
              style={{ color: '#6366f1' }}
              onClick={(e) => { e.stopPropagation(); onFeedback(id); }}
            />
          )}
          <Tag color={statusColor} style={{ fontSize: 11 }}>{statusLabel}</Tag>
        </div>
      </div>
      <div style={{ fontSize: 12, color: '#64748b', marginTop: 4 }}>
        {roleLabels[roleKey] || roleKey}
        {status === 'revision_requested' && feedback && (
          <span style={{ marginLeft: 8, color: '#6366f1' }}>待修改</span>
        )}
        {retryCount && retryCount > 0 && status === 'failed' && (
          <span style={{ marginLeft: 8, color: '#f59e0b' }}>重试 {retryCount} 次</span>
        )}
      </div>
    </Card>
  );
}
