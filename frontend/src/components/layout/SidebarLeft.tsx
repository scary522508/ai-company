import { useState } from 'react';
import { Button, Space, message, Popconfirm, Tag, Tooltip } from 'antd';
import { PlusOutlined, SyncOutlined, TeamOutlined } from '@ant-design/icons';
import RoleCard from '../role/RoleCard';

interface RoleData {
  id: string;
  role_id: string;
  display_name: string;
  role_key: string;
  model_name: string;
  instance_count: number;
}

interface RoleRequirement {
  role_key: string;
  min_instances: number;
  reason: string;
}

interface SidebarLeftProps {
  roles: RoleData[];
  roleRequirements: RoleRequirement[] | null;
  onAddRole: () => void;
  onRemoveRole: (companyRoleId: string) => void;
  onChangeInstance: (companyRoleId: string, delta: number) => void;
  onSyncRoles: (force: boolean) => Promise<number>;
}

// role_key → 中文名映射
const ROLE_DISPLAY_NAMES: Record<string, string> = {
  backend_dev: '后端开发', frontend_dev: '前端开发',
  backend_senior: '后端架构师', frontend_senior: '前端架构师',
  product_manager: '产品经理', architect: '系统架构师',
  test_writer: '测试工程师', code_reviewer: '代码审查',
  ui_designer: 'UI设计师', devops_writer: '运维工程师',
};

export default function SidebarLeft({ roles, roleRequirements, onAddRole, onRemoveRole, onChangeInstance, onSyncRoles }: SidebarLeftProps) {
  const [syncing, setSyncing] = useState(false);

  const handleSync = async (force: boolean) => {
    setSyncing(true);
    try {
      const count = await onSyncRoles(force);
      message.success(force ? `已强制同步 ${count} 个角色` : `同步完成，新增 ${count} 个角色`);
    } catch {
      message.error('同步失败');
    } finally {
      setSyncing(false);
    }
  };

  return (
    <div>
      {/* 架构师建议的角色需求 */}
      {roleRequirements && roleRequirements.length > 0 && (
        <div style={{ marginBottom: 16 }}>
          <div style={{ marginBottom: 8, fontWeight: 600, fontSize: 13, color: '#8c8c8c', display: 'flex', alignItems: 'center', gap: 4 }}>
            <TeamOutlined /> 架构建议
          </div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            {roleRequirements.map((req) => (
              <Tooltip key={req.role_key} title={req.reason}>
                <Tag color="blue" style={{ margin: 0 }}>
                  {ROLE_DISPLAY_NAMES[req.role_key] || req.role_key} ×{req.min_instances}
                </Tag>
              </Tooltip>
            ))}
          </div>
        </div>
      )}

      <div style={{ marginBottom: 16, fontWeight: 600, fontSize: 15 }}>岗位管理</div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        {roles.map((role) => (
          <RoleCard
            key={role.id}
            name={role.display_name}
            model={role.model_name}
            instanceCount={role.instance_count}
            onIncrease={() => onChangeInstance(role.id, 1)}
            onDecrease={() => onChangeInstance(role.id, -1)}
            onRemove={() => onRemoveRole(role.id)}
          />
        ))}
      </div>
      <Space direction="vertical" style={{ width: '100%', marginTop: 16 }}>
        <Button
          type="dashed"
          icon={<PlusOutlined />}
          block
          onClick={onAddRole}
        >
          新增角色
        </Button>
        <Space style={{ width: '100%' }}>
          <Button
            size="small"
            icon={<SyncOutlined spin={syncing} />}
            loading={syncing}
            onClick={() => handleSync(false)}
          >
            同步角色
          </Button>
          <Popconfirm
            title="强制同步将覆盖已修改的提示词和配置，确定？"
            onConfirm={() => handleSync(true)}
            okText="确定覆盖"
            cancelText="取消"
          >
            <Button size="small" disabled={syncing}>
              强制同步
            </Button>
          </Popconfirm>
        </Space>
      </Space>
    </div>
  );
}
