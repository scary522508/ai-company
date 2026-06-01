import { useState, useEffect } from 'react';
import { Modal, List, Tag, Empty, Spin, Typography } from 'antd';
import { rolesApi, type Role } from '../../api/agents';

const { Text } = Typography;

interface AddRoleModalProps {
  open: boolean;
  existingRoleIds: string[];
  onClose: () => void;
  onSelect: (roleId: string) => void;
}

export default function AddRoleModal({ open, existingRoleIds, onClose, onSelect }: AddRoleModalProps) {
  const [roles, setRoles] = useState<Role[]>([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!open) return;
    setLoading(true);
    rolesApi.list()
      .then((res) => setRoles(res.data))
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [open]);

  const available = roles.filter((r) => !existingRoleIds.includes(r.id));

  return (
    <Modal
      title="添加角色"
      open={open}
      onCancel={onClose}
      footer={null}
      width={420}
    >
      {loading ? (
        <div style={{ textAlign: 'center', padding: 24 }}><Spin /></div>
      ) : available.length === 0 ? (
        <Empty description="所有角色已添加" />
      ) : (
        <List
          dataSource={available}
          renderItem={(role) => (
            <List.Item
              style={{ cursor: 'pointer', borderRadius: 8, padding: '8px 12px' }}
              onClick={() => { onSelect(role.id); onClose(); }}
            >
              <List.Item.Meta
                title={role.display_name}
                description={
                  <span>
                    <Tag color="blue" style={{ fontSize: 11 }}>{role.role_key}</Tag>
                    <Text type="secondary" style={{ fontSize: 12 }}>{role.model_name}</Text>
                  </span>
                }
              />
            </List.Item>
          )}
        />
      )}
    </Modal>
  );
}
