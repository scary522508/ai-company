import { useEffect, useState, useCallback } from 'react';
import {
  Drawer, Button, Tag, Select, Input, InputNumber, Slider,
  Space, Popconfirm, message, Empty, Spin, Form, Tooltip, Divider,
} from 'antd';
import {
  PlusOutlined, DeleteOutlined, SaveOutlined, LockOutlined,
  EditOutlined, ApiOutlined, KeyOutlined, SettingOutlined,
  ToolOutlined, CrownOutlined, DownOutlined, RightOutlined,
} from '@ant-design/icons';
import { type Role, type RoleFormData, type RoleUpdateData, rolesApi, toolsApi } from '../../api/agents';

const { TextArea } = Input;

const PROVIDER_OPTIONS = [
  { value: 'openai', label: 'OpenAI 兼容 (智谱/DeepSeek/GPT)' },
  { value: 'anthropic', label: 'Anthropic (Claude)' },
  { value: 'ollama', label: 'Ollama (本地模型)' },
];

const PROVIDER_DEFAULTS: Record<string, { apiBase: string; model: string }> = {
  openai: { apiBase: 'https://open.bigmodel.cn/api/paas/v4', model: 'glm-5.1' },
  anthropic: { apiBase: 'https://api.anthropic.com', model: 'claude-sonnet-4-20250514' },
  ollama: { apiBase: 'http://localhost:11434', model: 'llama3' },
};

interface ModelConfigDrawerProps {
  open: boolean;
  onClose: () => void;
}

export default function ModelConfigDrawer({ open, onClose }: ModelConfigDrawerProps) {
  const [roles, setRoles] = useState<Role[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState<string | null>(null);
  const [toolCategories, setToolCategories] = useState<string[]>([]);
  const [createOpen, setCreateOpen] = useState(false);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [form] = Form.useForm();

  const fetchRoles = useCallback(async () => {
    setLoading(true);
    try {
      const res = await rolesApi.list();
      setRoles(res.data);
    } catch {
      message.error('加载角色列表失败');
    } finally {
      setLoading(false);
    }
  }, []);

  const fetchTools = useCallback(async () => {
    try {
      const res = await toolsApi.listCategories();
      setToolCategories(res.data.categories || []);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    if (open) {
      fetchRoles();
      fetchTools();
    }
  }, [open, fetchRoles, fetchTools]);

  const [editStates, setEditStates] = useState<Record<string, Partial<Role>>>({});

  const handleFieldChange = (roleId: string, field: string, value: unknown) => {
    setEditStates((prev) => ({
      ...prev,
      [roleId]: { ...prev[roleId], [field]: value },
    }));
  };

  const getCurrentValue = (role: Role, field: keyof Role) => {
    const edited = editStates[role.id];
    if (edited && edited[field] !== undefined) return edited[field];
    return role[field];
  };

  const isEdited = (role: Role) => !!editStates[role.id];

  const handleSave = async (role: Role) => {
    const edited = editStates[role.id];
    if (!edited) return;

    setSaving(role.id);
    try {
      const data: RoleUpdateData = { ...edited };
      const res = await rolesApi.update(role.id, data);
      setRoles((prev) => prev.map((r) => (r.id === role.id ? res.data : r)));
      setEditStates((prev) => {
        const next = { ...prev };
        delete next[role.id];
        return next;
      });
      message.success('保存成功');
    } catch {
      message.error('保存失败');
    } finally {
      setSaving(null);
    }
  };

  const handleDelete = async (roleId: string) => {
    try {
      await rolesApi.remove(roleId);
      setRoles((prev) => prev.filter((r) => r.id !== roleId));
      if (expandedId === roleId) setExpandedId(null);
      message.success('删除成功');
    } catch (e: unknown) {
      const errMsg = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail || '删除失败';
      message.error(errMsg);
    }
  };

  const handleCreate = async () => {
    try {
      const values = await form.validateFields();
      const data: RoleFormData = {
        role_key: values.role_key,
        display_name: values.display_name,
        system_prompt: values.system_prompt || '',
        model_provider: values.model_provider || 'anthropic',
        model_name: values.model_name || 'glm-5.1',
        temperature: values.temperature ?? 0.5,
        max_instances: values.max_instances ?? 3,
        tools: values.tools || [],
        api_base: values.api_base || '',
        api_key: values.api_key || '',
      };
      const res = await rolesApi.create(data);
      setRoles((prev) => [...prev, res.data]);
      setCreateOpen(false);
      form.resetFields();
      message.success('角色创建成功');
    } catch {
      message.error('创建失败');
    }
  };

  const toggleTool = (roleId: string, toolCat: string) => {
    const currentTools = (getCurrentValue(
      { ...roles.find((r) => r.id === roleId)!, [toolCat]: undefined },
      'tools'
    ) as string[]) || [];
    const newTools = currentTools.includes(toolCat)
      ? currentTools.filter((t) => t !== toolCat)
      : [...currentTools, toolCat];
    handleFieldChange(roleId, 'tools', newTools);
  };

  const toggleExpand = (roleId: string) => {
    setExpandedId((prev) => (prev === roleId ? null : roleId));
  };

  const providerPlaceholders: Record<string, string> = {
    anthropic: 'https://api.anthropic.com',
    openai: 'https://api.openai.com/v1',
    ollama: 'http://localhost:11434',
  };

  return (
    <>
      <Drawer
        title={
          <Space>
            <SettingOutlined />
            全局模型配置
          </Space>
        }
        placement="right"
        size="large"
        open={open}
        onClose={onClose}
        extra={
          <Button
            type="primary"
            icon={<PlusOutlined />}
            onClick={() => setCreateOpen(true)}
          >
            新增角色
          </Button>
        }
        styles={{ body: { padding: '12px 16px', display: 'flex', flexDirection: 'column', gap: 8 } }}
      >
        {loading ? (
          <div style={{ textAlign: 'center', padding: 60 }}>
            <Spin size="large" />
          </div>
        ) : roles.length === 0 ? (
          <Empty description="暂无角色" />
        ) : (
          roles.map((role) => {
            const provider = (getCurrentValue(role, 'model_provider') as string) || role.model_provider;
            const showApiKey = provider !== 'ollama';
            const edited = isEdited(role);
            const expanded = expandedId === role.id;

            return (
              <div
                key={role.id}
                style={{
                  borderRadius: 12,
                  border: '1px solid var(--ant-color-border, #f0f0f0)',
                  background: expanded ? '#fff' : '#fafafa',
                  overflow: 'hidden',
                }}
              >
                {/* 折叠头部 — 始终可见 */}
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    padding: '10px 14px',
                    cursor: 'pointer',
                    userSelect: 'none',
                  }}
                  onClick={() => toggleExpand(role.id)}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, flex: 1, minWidth: 0 }}>
                    {expanded
                      ? <DownOutlined style={{ fontSize: 10, color: '#94a3b8' }} />
                      : <RightOutlined style={{ fontSize: 10, color: '#94a3b8' }} />
                    }
                    <span style={{ fontWeight: 600, fontSize: 14 }}>{role.display_name}</span>
                    {role.is_preset && <Tag color="gold" icon={<CrownOutlined />} style={{ fontSize: 11 }}>预设</Tag>}
                    <Tag color="blue" style={{ fontSize: 11 }}>{role.role_key}</Tag>
                    <span style={{ fontSize: 12, color: '#94a3b8', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {provider} · {(getCurrentValue(role, 'model_name') as string) || role.model_name}
                    </span>
                    {edited && <Tag color="orange" style={{ fontSize: 11 }}>已修改</Tag>}
                  </div>
                  <Space size={4} onClick={(e) => e.stopPropagation()}>
                    {edited && (
                      <Button
                        type="primary"
                        size="small"
                        icon={<SaveOutlined />}
                        loading={saving === role.id}
                        onClick={() => handleSave(role)}
                      >
                        保存
                      </Button>
                    )}
                    {!role.is_preset && (
                      <Popconfirm
                        title="确定删除此角色？"
                        description="删除后不可恢复"
                        onConfirm={() => handleDelete(role.id)}
                        okText="确定"
                        cancelText="取消"
                      >
                        <Button type="text" size="small" icon={<DeleteOutlined />} danger />
                      </Popconfirm>
                    )}
                    {role.is_preset && (
                      <Tooltip title="系统预设角色不允许删除">
                        <Button type="text" size="small" icon={<LockOutlined />} disabled />
                      </Tooltip>
                    )}
                  </Space>
                </div>

                {/* 展开内容 */}
                {expanded && (
                  <div style={{ padding: '6px 14px 14px', display: 'flex', flexDirection: 'column', gap: 10 }}>
                    {/* 模型提供商 */}
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <ApiOutlined style={{ color: '#64748b', width: 16 }} />
                      <span style={{ fontSize: 13, color: '#64748b', minWidth: 56 }}>提供商</span>
                      <Select
                        size="small"
                        value={provider}
                        style={{ flex: 1 }}
                        options={PROVIDER_OPTIONS}
                        onChange={(v) => {
                          handleFieldChange(role.id, 'model_provider', v);
                          const defaults = PROVIDER_DEFAULTS[v];
                          if (defaults) {
                            handleFieldChange(role.id, 'model_name', defaults.model);
                            if (!role.api_base) {
                              handleFieldChange(role.id, 'api_base', defaults.apiBase);
                            }
                          }
                        }}
                      />
                    </div>

                    {/* 模型名称 */}
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <SettingOutlined style={{ color: '#64748b', width: 16 }} />
                      <span style={{ fontSize: 13, color: '#64748b', minWidth: 56 }}>模型</span>
                      <Input
                        size="small"
                        value={(getCurrentValue(role, 'model_name') as string) || ''}
                        placeholder="模型名称"
                        style={{ flex: 1 }}
                        onChange={(e) => handleFieldChange(role.id, 'model_name', e.target.value)}
                      />
                    </div>

                    {/* Temperature */}
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <EditOutlined style={{ color: '#64748b', width: 16 }} />
                      <span style={{ fontSize: 13, color: '#64748b', minWidth: 56 }}>温度</span>
                      <Slider
                        min={0}
                        max={1}
                        step={0.1}
                        value={(getCurrentValue(role, 'temperature') as number) ?? 0.5}
                        style={{ flex: 1, margin: '4px 0' }}
                        onChange={(v) => handleFieldChange(role.id, 'temperature', v)}
                      />
                      <span style={{ fontSize: 13, minWidth: 28, textAlign: 'right' }}>
                        {(getCurrentValue(role, 'temperature') as number ?? 0.5).toFixed(1)}
                      </span>
                    </div>

                    <Divider style={{ margin: '4px 0' }} />

                    {/* API Base */}
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <ApiOutlined style={{ color: '#64748b', width: 16 }} />
                      <span style={{ fontSize: 13, color: '#64748b', minWidth: 56 }}>API 地址</span>
                      <Input
                        size="small"
                        value={(getCurrentValue(role, 'api_base') as string) ?? ''}
                        placeholder={providerPlaceholders[provider] || 'API Base URL'}
                        style={{ flex: 1 }}
                        onChange={(e) => handleFieldChange(role.id, 'api_base', e.target.value)}
                      />
                    </div>

                    {/* API Key */}
                    {showApiKey && (
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                        <KeyOutlined style={{ color: '#64748b', width: 16 }} />
                        <span style={{ fontSize: 13, color: '#64748b', minWidth: 56 }}>API Key</span>
                        <Input.Password
                          size="small"
                          value={(getCurrentValue(role, 'api_key') as string) ?? ''}
                          placeholder="sk-..."
                          style={{ flex: 1 }}
                          onChange={(e) => handleFieldChange(role.id, 'api_key', e.target.value)}
                        />
                      </div>
                    )}

                    <Divider style={{ margin: '4px 0' }} />

                    {/* 工具 */}
                    <div style={{ display: 'flex', alignItems: 'flex-start', gap: 8 }}>
                      <ToolOutlined style={{ color: '#64748b', width: 16, marginTop: 2 }} />
                      <span style={{ fontSize: 13, color: '#64748b', minWidth: 56, marginTop: 2 }}>工具</span>
                      <div style={{ flex: 1, display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                        {toolCategories.map((cat) => {
                          const currentTools = (getCurrentValue(role, 'tools') as string[]) || role.tools || [];
                          const active = currentTools.includes(cat);
                          return (
                            <Tag
                              key={cat}
                              color={active ? 'blue' : 'default'}
                              style={{ cursor: 'pointer', userSelect: 'none' }}
                              onClick={() => toggleTool(role.id, cat)}
                            >
                              {cat}
                            </Tag>
                          );
                        })}
                      </div>
                    </div>
                  </div>
                )}
              </div>
            );
          })
        )}
      </Drawer>

      {/* 新增角色弹窗 */}
      <Drawer
        title="新增自定义角色"
        placement="right"
        size={'large'}
        open={createOpen}
        onClose={() => { setCreateOpen(false); form.resetFields(); }}
        extra={
          <Button type="primary" onClick={handleCreate}>创建</Button>
        }
      >
        <Form
          form={form}
          layout="vertical"
          size="small"
          initialValues={{
            model_provider: 'anthropic',
            model_name: 'glm-5.1',
            temperature: 0.5,
            max_instances: 3,
            tools: [],
          }}
        >
          <Form.Item name="role_key" label="角色标识" rules={[{ required: true, message: '请输入角色标识' }]}>
            <Input placeholder="如: devops_engineer" />
          </Form.Item>
          <Form.Item name="display_name" label="显示名称" rules={[{ required: true, message: '请输入显示名称' }]}>
            <Input placeholder="如: 运维工程师" />
          </Form.Item>
          <Form.Item name="system_prompt" label="System Prompt">
            <TextArea rows={3} placeholder="角色系统提示词..." />
          </Form.Item>
          <Form.Item name="model_provider" label="模型提供商">
            <Select options={PROVIDER_OPTIONS} />
          </Form.Item>
          <Form.Item name="model_name" label="模型名称">
            <Input placeholder="模型名称" />
          </Form.Item>
          <Form.Item name="temperature" label="Temperature">
            <Slider min={0} max={1} step={0.1} />
          </Form.Item>
          <Form.Item name="max_instances" label="最大实例数">
            <InputNumber min={1} max={10} style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="api_base" label="API 地址">
            <Input placeholder="留空使用默认地址" />
          </Form.Item>
          <Form.Item name="api_key" label="API Key">
            <Input.Password placeholder="留空使用环境变量" />
          </Form.Item>
          <Form.Item name="tools" label="工具">
            <Select
              mode="multiple"
              options={toolCategories.map((cat) => ({ value: cat, label: cat }))}
              placeholder="选择工具"
            />
          </Form.Item>
        </Form>
      </Drawer>
    </>
  );
}
