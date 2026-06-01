import { Card, Button, Tag, Space, Popconfirm } from 'antd';
import { PlusOutlined, MinusOutlined, DeleteOutlined } from '@ant-design/icons';

interface RoleCardProps {
  name: string;
  model: string;
  instanceCount: number;
  onIncrease: () => void;
  onDecrease: () => void;
  onRemove: () => void;
}

export default function RoleCard({ name, model, instanceCount, onIncrease, onDecrease, onRemove }: RoleCardProps) {
  return (
    <Card size="small" style={{ borderRadius: 12 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <div>
          <div style={{ fontWeight: 600, fontSize: 14, marginBottom: 4 }}>{name}</div>
          <Tag color="blue" style={{ fontSize: 11 }}>{model}</Tag>
          <span style={{ marginLeft: 8, fontSize: 13, color: '#64748b' }}>x{instanceCount}</span>
        </div>
        <Space size={4}>
          <Button
            type="text"
            size="small"
            icon={<PlusOutlined />}
            style={{ color: 'var(--color-success)' }}
            onClick={onIncrease}
          />
          <Button
            type="text"
            size="small"
            icon={<MinusOutlined />}
            style={{ color: 'var(--color-warning)' }}
            onClick={onDecrease}
            disabled={instanceCount <= 1}
          />
          <Popconfirm title="确定移除此角色？" onConfirm={onRemove} okText="确定" cancelText="取消">
            <Button type="text" size="small" icon={<DeleteOutlined />} danger />
          </Popconfirm>
        </Space>
      </div>
    </Card>
  );
}
