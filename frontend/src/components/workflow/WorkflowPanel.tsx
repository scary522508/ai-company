import { useState } from 'react';
import { Alert, Button, Space, Modal, Input, Select, message, Timeline } from 'antd';
import {
  CheckOutlined, CloseOutlined, RocketOutlined, StopOutlined,
  RedoOutlined, PlusOutlined, BranchesOutlined, EditOutlined,
  NodeIndexOutlined,
} from '@ant-design/icons';
import { workflowApi, type CompanyVersion } from '../../api/workflow';
import { useTaskStore } from '../../store/taskStore';
import ImpactAnalysisPanel from '../task/ImpactAnalysisPanel';

interface WorkflowPanelProps {
  stage: string;
  analysisReport: string | null;
  failureReason?: string | null;
  onApprove: () => void;
  onReject: () => void;
  onStartExecution: () => void;
  onCancel: () => void;
  onResume: () => void;
  onResolveConflicts: () => void;
  companyId?: string;
}

const stageLabels: Record<string, string> = {
  draft: '草稿',
  idle: '等待需求',
  analyzing: 'AI 分析中...',
  awaiting_review: '等待审核',
  approved: '已审核通过',
  decomposing: '任务拆解中...',
  decomposed: '任务已拆解',
  executing: '自动执行中',
  completed: '执行完成',
  failed: '执行失败',
  cancelled: '已取消',
  conflict_review: '冲突审核中',
};

export default function WorkflowPanel({
  stage, analysisReport, failureReason, onApprove, onReject, onStartExecution, onCancel,
  onResume, onResolveConflicts, companyId,
}: WorkflowPanelProps) {
  const [supplementOpen, setSupplementOpen] = useState(false);
  const [versionOpen, setVersionOpen] = useState(false);
  const [impactOpen, setImpactOpen] = useState(false);
  const [versions, setVersions] = useState<CompanyVersion[]>([]);
  const [newReq, setNewReq] = useState('');
  const [changeSummary, setChangeSummary] = useState('');
  const [mode, setMode] = useState<'append' | 'replace'>('append');

  const isRunning = stage === 'analyzing' || stage === 'decomposing' || stage === 'executing';
  const [resumeLoading, setResumeLoading] = useState(false);

  const handleResume = async () => {
    if (resumeLoading) return;
    setResumeLoading(true);
    try {
      await onResume();
    } finally {
      setResumeLoading(false);
    }
  };

  const handleStartExecution = async () => {
    if (resumeLoading) return;
    setResumeLoading(true);
    try {
      await onStartExecution();
    } finally {
      setResumeLoading(false);
    }
  };
  const [editingReport, setEditingReport] = useState(false);
  const [reportDraft, setReportDraft] = useState('');

  const handleEditReport = () => {
    if (!analysisReport || !companyId) return;
    setReportDraft(analysisReport);
    setEditingReport(true);
  };

  const handleSaveReport = async () => {
    if (!companyId) return;
    try {
      await workflowApi.updateAnalysisReport(companyId, reportDraft);
      message.success('分析报告已更新');
      setEditingReport(false);
      // 刷新 workflow state
      await useTaskStore.getState().fetchWorkflowState(companyId);
    } catch {
      message.error('更新分析报告失败');
    }
  };

  const handleSupplement = async () => {
    if (!newReq.trim() || !companyId) return;
    try {
      await useTaskStore.getState().updateRequirement(
        companyId, newReq.trim(), changeSummary.trim() || undefined, mode
      );
      message.success('需求已补充');
      setSupplementOpen(false);
      setNewReq('');
      setChangeSummary('');
    } catch {
      message.error('补充需求失败');
    }
  };

  const handleShowVersions = async () => {
    if (!companyId) return;
    try {
      const data = await useTaskStore.getState().fetchCompanyVersions(companyId);
      setVersions(data);
      setVersionOpen(true);
    } catch {
      message.error('获取版本历史失败');
    }
  };

  return (
    <div style={{ marginBottom: 20 }}>
      <div style={{ marginBottom: 12, fontWeight: 600, fontSize: 15 }}>工作流状态</div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        <Alert
          type={
            stage === 'failed' ? 'error' :
            stage === 'completed' ? 'success' :
            stage === 'executing' ? 'warning' :
            stage === 'conflict_review' ? 'error' :
            stage === 'cancelled' ? 'warning' : 'info'
          }
          title={stageLabels[stage] || stage}
          showIcon
          style={{ borderRadius: 12 }}
        />
        {analysisReport && !editingReport && (
          <div style={{
            marginBottom: 8,
            maxHeight: 160,
            overflow: 'auto',
            padding: '8px 12px',
            borderRadius: 12,
            background: 'var(--ant-color-success-bg, #f6ffed)',
            border: '1px solid var(--ant-color-success-border, #b7eb8f)',
            fontSize: 13,
          }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
              <span style={{ fontWeight: 600 }}>分析报告</span>
              {(stage === 'awaiting_review' || stage === 'idle') && (
                <Button type="link" size="small" icon={<EditOutlined />} onClick={handleEditReport}>编辑</Button>
              )}
            </div>
            <pre style={{ whiteSpace: 'pre-wrap', margin: 0 }}>{analysisReport}</pre>
          </div>
        )}
        {editingReport && (
          <div style={{
            marginBottom: 8,
            padding: '8px 12px',
            borderRadius: 12,
            background: 'var(--bg-card, #fff)',
            border: '1px solid var(--border-color, #e2e8f0)',
            fontSize: 13,
          }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
              <span style={{ fontWeight: 600 }}>编辑分析报告</span>
              <Space size="small">
                <Button size="small" type="primary" onClick={handleSaveReport}>保存</Button>
                <Button size="small" onClick={() => setEditingReport(false)}>取消</Button>
              </Space>
            </div>
            <Input.TextArea
              value={reportDraft}
              onChange={(e) => setReportDraft(e.target.value)}
              rows={8}
              style={{ fontSize: 13 }}
            />
          </div>
        )}
        {stage === 'awaiting_review' && (
          <Space>
            <Button type="primary" icon={<CheckOutlined />} onClick={onApprove}>审核通过</Button>
            <Button danger icon={<CloseOutlined />} onClick={onReject}>驳回</Button>
          </Space>
        )}
        {(stage === 'approved' || stage === 'decomposed') && (
          <Space>
            <Button type="primary" icon={<RocketOutlined />} onClick={handleStartExecution} loading={resumeLoading} disabled={resumeLoading} style={{ background: 'var(--color-success)', borderColor: 'var(--color-success)' }}>
              确认自动化开发
            </Button>
            <Button icon={<PlusOutlined />} onClick={() => setSupplementOpen(true)}>补充需求</Button>
          </Space>
        )}
        {stage === 'failed' && (
          <>
            {failureReason && (
              <div style={{
                padding: '8px 12px',
                borderRadius: 12,
                background: 'var(--ant-color-error-bg, #fff2f0)',
                border: '1px solid var(--ant-color-error-border, #ffccc7)',
                fontSize: 13,
                color: '#cf1322',
              }}>
                <div style={{ marginBottom: 4, fontWeight: 600 }}>失败原因</div>
                <pre style={{ whiteSpace: 'pre-wrap', margin: 0 }}>{failureReason}</pre>
              </div>
            )}
            <Space>
              <Button type="primary" icon={<RedoOutlined />} onClick={handleResume} loading={resumeLoading} disabled={resumeLoading} style={{ background: '#f59e0b', borderColor: '#f59e0b' }}>
                重新执行
              </Button>
              <Button icon={<PlusOutlined />} onClick={() => setSupplementOpen(true)}>补充需求</Button>
            </Space>
          </>
        )}
        {stage === 'completed' && (
          <Space>
            <Button icon={<PlusOutlined />} onClick={() => setSupplementOpen(true)}>补充需求</Button>
            <Button icon={<BranchesOutlined />} onClick={handleShowVersions}>版本历史</Button>
            <Button icon={<NodeIndexOutlined />} onClick={() => setImpactOpen(true)}>影响分析</Button>
          </Space>
        )}
        {stage === 'conflict_review' && (
          <Button type="primary" icon={<CheckOutlined />} onClick={onResolveConflicts}>
            确认冲突方案，继续执行
          </Button>
        )}
        {stage === 'cancelled' && (
          <Space>
            <Button type="primary" icon={<RedoOutlined />} onClick={handleResume} loading={resumeLoading} disabled={resumeLoading} style={{ background: '#f59e0b', borderColor: '#f59e0b' }}>
              继续执行
            </Button>
            <Button icon={<PlusOutlined />} onClick={() => setSupplementOpen(true)} disabled={resumeLoading}>补充需求</Button>
          </Space>
        )}
        {isRunning && (
          <Button danger icon={<StopOutlined />} onClick={onCancel}>
            中断执行
          </Button>
        )}
        {/* 补充需求弹窗 */}
        <Modal
          title="补充需求"
          open={supplementOpen}
          onOk={handleSupplement}
          onCancel={() => setSupplementOpen(false)}
          okText="提交"
          cancelText="取消"
          width={520}
        >
          <div style={{ marginBottom: 12 }}>
            <div style={{ marginBottom: 6, fontWeight: 500 }}>模式</div>
            <Select value={mode} onChange={setMode} style={{ width: '100%' }}>
              <Select.Option value="append">追加模式（保留原有需求，追加新内容）</Select.Option>
              <Select.Option value="replace">替换模式（用新内容完全替换原有需求）</Select.Option>
            </Select>
          </div>
          <div style={{ marginBottom: 12 }}>
            <div style={{ marginBottom: 6, fontWeight: 500 }}>变更摘要（可选）</div>
            <Input.TextArea
              value={changeSummary}
              onChange={(e) => setChangeSummary(e.target.value)}
              placeholder="简要描述本次需求变更..."
              rows={2}
            />
          </div>
          <div>
            <div style={{ marginBottom: 6, fontWeight: 500 }}>新增需求内容</div>
            <Input.TextArea
              value={newReq}
              onChange={(e) => setNewReq(e.target.value)}
              placeholder="请输入补充的需求..."
              rows={6}
            />
          </div>
        </Modal>
        {/* 版本历史弹窗 */}
        <Modal
          title="需求版本历史"
          open={versionOpen}
          onCancel={() => setVersionOpen(false)}
          footer={null}
          width={600}
        >
          {versions.length === 0 ? (
            <div style={{ textAlign: 'center', color: '#94a3b8', padding: 24 }}>暂无版本记录</div>
          ) : (
            <Timeline
              items={versions.map((v) => ({
                children: (
                  <div>
                    <div style={{ fontWeight: 600 }}>版本 {v.version}</div>
                    <div style={{ fontSize: 12, color: '#64748b', margin: '4px 0' }}>
                      {v.change_summary || '-'} · {new Date(v.created_at).toLocaleString()}
                    </div>
                    <pre style={{
                      whiteSpace: 'pre-wrap',
                      fontSize: 12,
                      background: 'var(--bg-primary, #f8fafc)',
                      padding: 8,
                      borderRadius: 8,
                      maxHeight: 120,
                      overflow: 'auto',
                    }}>
                      {v.requirement}
                    </pre>
                  </div>
                ),
              }))}
            />
          )}
        </Modal>
        <ImpactAnalysisPanel
          open={impactOpen}
          companyId={companyId || ''}
          onClose={() => setImpactOpen(false)}
        />
      </div>
    </div>
  );
}
