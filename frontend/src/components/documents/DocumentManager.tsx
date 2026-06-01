import { useEffect, useState } from 'react';
import { Card, Upload, Button, Table, Tag, Popconfirm, message, Space, Select, Input, Typography } from 'antd';
import { UploadOutlined, DeleteOutlined, FileOutlined, InboxOutlined } from '@ant-design/icons';
import type { UploadProps } from 'antd';
import { useCompanyStore } from '../../store/companyStore';
import type { Document } from '../../api/companies';

const { Text } = Typography;

const categoryOptions = [
  { value: 'reference', label: '参考文档' },
  { value: 'requirement', label: '需求文档' },
  { value: 'design', label: '设计文档' },
  { value: 'other', label: '其他' },
];

const categoryColors: Record<string, string> = {
  reference: '#3b82f6',
  requirement: '#f59e0b',
  design: '#8b5cf6',
  other: '#94a3b8',
};

function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes}B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)}KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)}MB`;
}

export default function DocumentManager({ companyId }: { companyId: string }) {
  const { documents, fetchDocuments, uploadDocument, deleteDocument } = useCompanyStore();
  const [uploading, setUploading] = useState(false);

  useEffect(() => {
    if (companyId) fetchDocuments(companyId);
  }, [companyId, fetchDocuments]);

  const handleUpload = async (file: File) => {
    setUploading(true);
    try {
      await uploadDocument(companyId, file, 'reference');
      message.success(`${file.name} 上传成功`);
    } catch {
      message.error(`${file.name} 上传失败`);
    } finally {
      setUploading(false);
    }
    return false;
  };

  const handleDelete = async (doc: Document) => {
    try {
      await deleteDocument(companyId, doc.id);
      message.success('文档已删除');
    } catch {
      message.error('删除失败');
    }
  };

  const uploadProps: UploadProps = {
    beforeUpload: (file) => {
      if (file.size > 10 * 1024 * 1024) {
        message.error('文件大小不能超过 10MB');
        return Upload.LIST_IGNORE;
      }
      handleUpload(file);
      return false;
    },
    showUploadList: false,
    multiple: true,
  };

  const columns = [
    {
      title: '文件名',
      dataIndex: 'original_name',
      key: 'name',
      render: (name: string) => (
        <Space>
          <FileOutlined />
          <Text ellipsis style={{ maxWidth: 200 }}>{name}</Text>
        </Space>
      ),
    },
    {
      title: '分类',
      dataIndex: 'category',
      key: 'category',
      width: 100,
      render: (category: string) => (
        <Tag color={categoryColors[category] || '#94a3b8'}>
          {categoryOptions.find((c) => c.value === category)?.label || category}
        </Tag>
      ),
    },
    {
      title: '大小',
      dataIndex: 'size_bytes',
      key: 'size',
      width: 80,
      render: (size: number) => formatSize(size),
    },
    {
      title: '操作',
      key: 'action',
      width: 60,
      render: (_: unknown, record: Document) => (
        <Popconfirm title="确认删除？" onConfirm={() => handleDelete(record)}>
          <Button type="text" danger size="small" icon={<DeleteOutlined />} />
        </Popconfirm>
      ),
    },
  ];

  return (
    <Card
      title="参考文档"
      size="small"
      style={{ marginTop: 12 }}
      extra={
        <Upload {...uploadProps}>
          <Button icon={<UploadOutlined />} size="small" loading={uploading}>
            上传
          </Button>
        </Upload>
      }
    >
      <Upload.Dragger
        {...uploadProps}
        style={{ marginBottom: documents.length > 0 ? 12 : 0 }}
      >
        <p className="ant-upload-drag-icon">
          <InboxOutlined style={{ color: '#6366f1' }} />
        </p>
        <p style={{ fontSize: 13 }}>拖拽文件到此处上传</p>
        <p style={{ fontSize: 11, color: '#94a3b8' }}>支持所有文件类型，单文件最大 10MB</p>
      </Upload.Dragger>

      {documents.length > 0 && (
        <Table
          dataSource={documents}
          columns={columns}
          size="small"
          pagination={false}
          rowKey="id"
          style={{ marginTop: 8 }}
        />
      )}
    </Card>
  );
}
