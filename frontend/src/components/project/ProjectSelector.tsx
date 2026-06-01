import { useState, useRef, useEffect } from 'react';
import { Input, Button, Modal, Popconfirm } from 'antd';
import { PlusOutlined, SearchOutlined, DeleteOutlined } from '@ant-design/icons';
import './ProjectSelector.css';

interface Project {
  id: string;
  name: string;
}

interface ProjectSelectorProps {
  companies: Project[];
  currentCompanyId: string | null;
  onSelect: (id: string) => void;
  onCreate: (name: string) => void;
  onDelete?: (id: string) => void;
}

export default function ProjectSelector({ companies, currentCompanyId, onSelect, onCreate, onDelete }: ProjectSelectorProps) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState('');
  const [modalOpen, setModalOpen] = useState(false);
  const [newName, setNewName] = useState('');
  const ref = useRef<HTMLDivElement>(null);
  const popconfirmOpenRef = useRef(false);

  useEffect(() => {
    const handler = (e: MouseEvent) => {
      // Popconfirm 打开期间不关闭下拉
      if (popconfirmOpenRef.current) return;
      if (ref.current && !ref.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, []);

  const filtered = companies.filter((c) => c.name.toLowerCase().includes(search.toLowerCase()));
  const current = companies.find((c) => c.id === currentCompanyId);

  const handleCreate = () => {
    const name = newName.trim();
    if (!name) return;
    onCreate(name);
    setNewName('');
    setModalOpen(false);
    setOpen(false);
  };

  const handleDelete = async (id: string) => {
    popconfirmOpenRef.current = false;
    await onDelete?.(id);
    setOpen(false);
  };

  return (
    <>
      <div className="project-selector" ref={ref}>
        <div className="project-selector-trigger" onClick={() => setOpen(!open)}>
          <span style={{ fontWeight: 600, fontSize: 14 }}>{current?.name || '选择项目'}</span>
          <span style={{ fontSize: 12, color: '#64748b', marginLeft: 8 }}>▼</span>
        </div>
        <Button
          type="primary"
          shape="circle"
          size="small"
          icon={<PlusOutlined />}
          onClick={() => setModalOpen(true)}
        />
        {open && (
          <div className="project-selector-dropdown">
            <Input
              prefix={<SearchOutlined />}
              placeholder="搜索项目..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              size="small"
            />
            <div className="project-selector-list">
              {filtered.map((c) => (
                <div
                  key={c.id}
                  className={`project-selector-item ${c.id === currentCompanyId ? 'active' : ''}`}
                  onClick={() => {
                    onSelect(c.id);
                    setOpen(false);
                  }}
                >
                  <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{c.name}</span>
                  {c.id !== currentCompanyId && (
                    <Popconfirm
                      title="确认删除此项目？"
                      description="将删除所有关联数据（任务、日志等），工作目录文件保留"
                      onConfirm={() => handleDelete(c.id)}
                      onOpenChange={(visible) => { popconfirmOpenRef.current = visible; }}
                      okText="删除"
                      cancelText="取消"
                      okButtonProps={{ danger: true, size: 'small' }}
                      cancelButtonProps={{ size: 'small' }}
                    >
                      <Button
                        type="text"
                        size="small"
                        danger
                        icon={<DeleteOutlined />}
                        onClick={(e) => e.stopPropagation()}
                        style={{ opacity: 0.5 }}
                        className="project-selector-delete-btn"
                      />
                    </Popconfirm>
                  )}
                </div>
              ))}
              {filtered.length === 0 && (
                <div style={{ padding: '12px', color: '#94a3b8', textAlign: 'center', fontSize: 13 }}>
                  无匹配项目
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      <Modal
        title="新建项目"
        open={modalOpen}
        onOk={handleCreate}
        onCancel={() => { setModalOpen(false); setNewName(''); }}
        okText="创建"
        cancelText="取消"
        okButtonProps={{ disabled: !newName.trim() }}
      >
        <Input
          placeholder="请输入项目名称"
          value={newName}
          onChange={(e) => setNewName(e.target.value)}
          onPressEnter={handleCreate}
          autoFocus
        />
      </Modal>
    </>
  );
}
