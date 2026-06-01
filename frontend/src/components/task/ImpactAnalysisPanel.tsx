import { useState } from 'react';
import { Drawer, Input, Table, Tag, Button, Space, Spin, Empty, Typography } from 'antd';
import { SearchOutlined, NodeIndexOutlined } from '@ant-design/icons';
import { impactApi, type FileImpactResponse, type FileImpactIndexEntry } from '../../api/tasks';

const { Text } = Typography;

interface ImpactAnalysisPanelProps {
  open: boolean;
  companyId: string;
  onClose: () => void;
}

export default function ImpactAnalysisPanel({ open, companyId, onClose }: ImpactAnalysisPanelProps) {
  const [filePath, setFilePath] = useState('');
  const [loading, setLoading] = useState(false);
  const [indexLoading, setIndexLoading] = useState(false);
  const [result, setResult] = useState<FileImpactResponse | null>(null);
  const [fileIndex, setFileIndex] = useState<FileImpactIndexEntry[]>([]);

  const handleAnalyze = async () => {
    if (!filePath.trim()) return;
    setLoading(true);
    try {
      const res = await impactApi.analyzeFile(companyId, filePath.trim());
      setResult(res.data);
    } catch {
      setResult(null);
    } finally {
      setLoading(false);
    }
  };

  const handleLoadIndex = async () => {
    setIndexLoading(true);
    try {
      const res = await impactApi.getFileIndex(companyId);
      setFileIndex(res.data || []);
    } catch {
      setFileIndex([]);
    } finally {
      setIndexLoading(false);
    }
  };

  const taskColumns = [
    { title: '任务名称', dataIndex: 'task_name', key: 'name' },
    {
      title: '状态', dataIndex: 'status', key: 'status',
      render: (status: string) => <Tag>{status}</Tag>,
    },
    { title: '角色', dataIndex: 'role_key', key: 'role' },
  ];

  return (
    <Drawer
      title={<><NodeIndexOutlined style={{ marginRight: 8 }} />变更影响分析</>}
      open={open}
      onClose={onClose}
      width={600}
    >
      <Space direction="vertical" style={{ width: '100%' }} size="middle">
        <div>
          <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 8 }}>
            输入文件路径分析变更影响，或加载文件索引浏览
          </Text>
          <Space.Compact style={{ width: '100%' }}>
            <Input
              value={filePath}
              onChange={(e) => setFilePath(e.target.value)}
              placeholder="backend/app/models/user.py"
              onPressEnter={handleAnalyze}
              prefix={<SearchOutlined />}
            />
            <Button type="primary" onClick={handleAnalyze} loading={loading}>
              分析
            </Button>
          </Space.Compact>
        </div>

        {result && (
          <div>
            <div style={{ fontWeight: 600, marginBottom: 8 }}>
              分析结果: <Text code>{result.changed_file}</Text>
            </div>

            {result.affected_tasks.length > 0 && (
              <div style={{ marginBottom: 12 }}>
                <Text strong style={{ fontSize: 13 }}>直接受影响任务 ({result.affected_tasks.length})</Text>
                <Table
                  dataSource={result.affected_tasks}
                  columns={taskColumns}
                  size="small"
                  pagination={false}
                  rowKey="task_name"
                  style={{ marginTop: 4 }}
                />
              </div>
            )}

            {result.dependent_tasks.length > 0 && (
              <div style={{ marginBottom: 12 }}>
                <Text strong style={{ fontSize: 13 }}>下游依赖任务 ({result.dependent_tasks.length})</Text>
                <Table
                  dataSource={result.dependent_tasks}
                  columns={taskColumns}
                  size="small"
                  pagination={false}
                  rowKey="task_name"
                  style={{ marginTop: 4 }}
                />
              </div>
            )}

            {result.suggested_actions.length > 0 && (
              <div style={{ background: '#f8fafc', padding: 12, borderRadius: 8 }}>
                <Text strong style={{ fontSize: 13 }}>建议操作</Text>
                <ul style={{ margin: '4px 0 0 16px', fontSize: 12 }}>
                  {result.suggested_actions.map((action, i) => (
                    <li key={i}>{action}</li>
                  ))}
                </ul>
              </div>
            )}

            {result.affected_tasks.length === 0 && result.dependent_tasks.length === 0 && (
              <Empty description="未发现受影响的任务" image={Empty.PRESENTED_IMAGE_SIMPLE} />
            )}
          </div>
        )}

        <div>
          <Button type="dashed" onClick={handleLoadIndex} loading={indexLoading} block>
            加载文件索引
          </Button>
          {fileIndex.length > 0 && (
            <div style={{ marginTop: 8 }}>
              <Text type="secondary" style={{ fontSize: 12 }}>
                共 {fileIndex.length} 个文件被引用
              </Text>
              <div style={{ maxHeight: 300, overflowY: 'auto', marginTop: 4 }}>
                {fileIndex.map((entry, i) => (
                  <div
                    key={i}
                    style={{
                      padding: '4px 8px',
                      borderBottom: '1px solid #f1f5f9',
                      cursor: 'pointer',
                      fontSize: 12,
                    }}
                    onClick={() => { setFilePath(entry.file_path); }}
                  >
                    <Text code style={{ fontSize: 11 }}>{entry.file_path}</Text>
                    <div style={{ marginTop: 2 }}>
                      {entry.task_names.map((name, j) => (
                        <Tag key={j} style={{ fontSize: 10, marginRight: 4 }}>
                          {name}
                        </Tag>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </Space>
    </Drawer>
  );
}
