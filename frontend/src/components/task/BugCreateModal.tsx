import { useState } from 'react';
import { Modal, Select, Input, Tag, Button, Space, message } from 'antd';
import { BugOutlined, PlusOutlined, DeleteOutlined } from '@ant-design/icons';
import type { Task, BugTaskCreateRequest } from '../../api/tasks';

interface BugCreateModalProps {
  open: boolean;
  companyId: string;
  tasks: Task[];
  onClose: () => void;
  onSubmit: (data: BugTaskCreateRequest) => Promise<boolean>;
}

export default function BugCreateModal({ open, companyId, tasks, onClose, onSubmit }: BugCreateModalProps) {
  const [parentTaskId, setParentTaskId] = useState<string>('');
  const [description, setDescription] = useState('');
  const [severity, setSeverity] = useState<'critical' | 'warning' | 'info'>('critical');
  const [impactFiles, setImpactFiles] = useState<string[]>([]);
  const [impactFileInput, setImpactFileInput] = useState('');
  const [findings, setFindings] = useState<string[]>([]);
  const [findingInput, setFindingInput] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const completedTasks = tasks.filter(
    (t) => t.status === 'done' || t.status === 'failed'
  );

  const handleSubmit = async () => {
    if (!parentTaskId) {
      message.warning('请选择父任务');
      return;
    }
    if (!description.trim()) {
      message.warning('请描述 Bug');
      return;
    }
    setSubmitting(true);
    const ok = await onSubmit({
      parent_task_id: parentTaskId,
      description: description.trim(),
      severity,
      impact_files: impactFiles,
      findings,
    });
    setSubmitting(false);
    if (ok) {
      message.success('Bug 任务已创建');
      handleReset();
      onClose();
    } else {
      message.error('创建失败，请稍后重试');
    }
  };

  const handleReset = () => {
    setParentTaskId('');
    setDescription('');
    setSeverity('critical');
    setImpactFiles([]);
    setImpactFileInput('');
    setFindings([]);
    setFindingInput('');
  };

  const selectedTask = tasks.find((t) => t.id === parentTaskId);
  const autoFiles: string[] = (() => {
    if (!selectedTask?.execution_report) return [];
    const report = selectedTask.execution_report as Record<string, unknown>;
    return [
      ...((report.files_written as string[]) || []),
      ...((report.files_edited as string[]) || []),
    ].filter((v, i, a) => a.indexOf(v) === i).slice(0, 8);
  })();

  return (
    <Modal
      title={<><BugOutlined style={{ marginRight: 8 }} />报告 Bug</>}
      open={open}
      onCancel={() => { handleReset(); onClose(); }}
      onOk={handleSubmit}
      okText="创建 Bug 任务"
      cancelText="取消"
      confirmLoading={submitting}
      width={560}
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div>
          <div style={{ fontSize: 13, marginBottom: 4, fontWeight: 500 }}>父任务</div>
          <Select
            value={parentTaskId || undefined}
            onChange={(v) => { setParentTaskId(v); if (impactFiles.length === 0) setImpactFiles(autoFiles); }}
            placeholder="选择出现 Bug 的任务"
            style={{ width: '100%' }}
            options={completedTasks.map((t) => ({
              value: t.id,
              label: `${t.name} (${t.status})`,
            }))}
            showSearch
            filterOption={(input, option) =>
              (option?.label as string)?.toLowerCase().includes(input.toLowerCase())
            }
          />
        </div>

        <div>
          <div style={{ fontSize: 13, marginBottom: 4, fontWeight: 500 }}>严重程度</div>
          <Select
            value={severity}
            onChange={setSeverity}
            style={{ width: 120 }}
            options={[
              { value: 'critical', label: 'Critical' },
              { value: 'warning', label: 'Warning' },
              { value: 'info', label: 'Info' },
            ]}
          />
        </div>

        <div>
          <div style={{ fontSize: 13, marginBottom: 4, fontWeight: 500 }}>Bug 描述</div>
          <Input.TextArea
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="描述发现的问题..."
            rows={3}
          />
        </div>

        <div>
          <div style={{ fontSize: 13, marginBottom: 4, fontWeight: 500 }}>受影响文件</div>
          <Space wrap style={{ marginBottom: 4 }}>
            {impactFiles.map((f, i) => (
              <Tag key={i} closable onClose={() => setImpactFiles(impactFiles.filter((_, j) => j !== i))}>
                {f}
              </Tag>
            ))}
          </Space>
          <div style={{ display: 'flex', gap: 4 }}>
            <Input
              size="small"
              value={impactFileInput}
              onChange={(e) => setImpactFileInput(e.target.value)}
              placeholder="添加文件路径"
              onPressEnter={() => {
                if (impactFileInput.trim()) {
                  setImpactFiles([...impactFiles, impactFileInput.trim()]);
                  setImpactFileInput('');
                }
              }}
            />
            <Button size="small" icon={<PlusOutlined />} onClick={() => {
              if (impactFileInput.trim()) {
                setImpactFiles([...impactFiles, impactFileInput.trim()]);
                setImpactFileInput('');
              }
            }} />
            {autoFiles.length > 0 && (
              <Button size="small" type="dashed" onClick={() => setImpactFiles(autoFiles)}>
                自动填充
              </Button>
            )}
          </div>
        </div>

        <div>
          <div style={{ fontSize: 13, marginBottom: 4, fontWeight: 500 }}>具体发现</div>
          {findings.map((f, i) => (
            <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 4, marginBottom: 4 }}>
              <span style={{ flex: 1, fontSize: 12 }}>{f}</span>
              <Button size="small" type="text" danger icon={<DeleteOutlined />} onClick={() => setFindings(findings.filter((_, j) => j !== i))} />
            </div>
          ))}
          <div style={{ display: 'flex', gap: 4 }}>
            <Input
              size="small"
              value={findingInput}
              onChange={(e) => setFindingInput(e.target.value)}
              placeholder="添加一条发现"
              onPressEnter={() => {
                if (findingInput.trim()) {
                  setFindings([...findings, findingInput.trim()]);
                  setFindingInput('');
                }
              }}
            />
            <Button size="small" icon={<PlusOutlined />} onClick={() => {
              if (findingInput.trim()) {
                setFindings([...findings, findingInput.trim()]);
                setFindingInput('');
              }
            }} />
          </div>
        </div>
      </div>
    </Modal>
  );
}
