import { useState } from 'react';
import { Button, Input, Tooltip, message } from 'antd';
import { SettingOutlined, FolderOpenOutlined } from '@ant-design/icons';
import ProjectSelector from '../project/ProjectSelector';
import { filesystemApi } from '../../api/companies';

interface TopBarProps {
  companies: { id: string; name: string; workdir: string }[];
  currentCompanyId: string | null;
  onSelectCompany: (id: string) => void;
  onCreateCompany: (name: string) => void;
  workdir?: string;
  onUpdateWorkdir?: (companyId: string, workdir: string) => void;
  onOpenSettings: () => void;
  onDeleteProject?: (companyId: string) => void;
}

export default function TopBar({
  currentCompanyId,
  onSelectCompany,
  onCreateCompany,
  workdir = '/workspace/default',
  onUpdateWorkdir,
  onOpenSettings,
  onDeleteProject,
  companies,
}: TopBarProps) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');

  const startEdit = () => {
    setDraft(workdir);
    setEditing(true);
  };

  const commitEdit = () => {
    if (currentCompanyId && draft.trim() && draft !== workdir) {
      onUpdateWorkdir?.(currentCompanyId, draft.trim());
    }
    setEditing(false);
  };

  const cancelEdit = () => {
    setEditing(false);
  };

  const handlePickDirectory = async () => {
    try {
      // 传递浏览器窗口坐标，让对话框跟随浏览器
      const res = await filesystemApi.pickDirectory(
        window.screenX,
        window.screenY,
        window.outerWidth,
        window.outerHeight,
      );
      const { path: dirPath, error } = res.data;
      if (error) {
        message.error(error);
        return;
      }
      if (dirPath && currentCompanyId) {
        onUpdateWorkdir?.(currentCompanyId, dirPath);
      }
    } catch {
      message.error('打开目录选择器失败');
    }
  };

  return (
    <>
      <ProjectSelector
        companies={companies}
        currentCompanyId={currentCompanyId}
        onSelect={onSelectCompany}
        onCreate={onCreateCompany}
        onDelete={onDeleteProject}
      />
      <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 4 }}>
        <Tooltip title="浏览选择工作目录">
          <Button
            type="text"
            size="small"
            icon={<FolderOpenOutlined />}
            onClick={handlePickDirectory}
            style={{ color: '#64748b' }}
          />
        </Tooltip>
        {editing ? (
          <Input
            size="small"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onBlur={commitEdit}
            onPressEnter={commitEdit}
            onKeyDown={(e) => e.key === 'Escape' && cancelEdit()}
            autoFocus
            style={{ width: 280, fontSize: 13 }}
          />
        ) : (
          <span
            onClick={startEdit}
            style={{
              color: '#64748b',
              fontSize: 13,
              cursor: 'pointer',
              padding: '2px 6px',
              borderRadius: 4,
              transition: 'background 0.2s',
            }}
            onMouseEnter={(e) => (e.currentTarget.style.background = '#f1f5f9')}
            onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
            title="点击手动编辑路径"
          >
            {workdir}
          </span>
        )}
      </div>
      <Tooltip title="全局模型配置">
        <Button type="text" icon={<SettingOutlined />} onClick={onOpenSettings} />
      </Tooltip>
    </>
  );
}
