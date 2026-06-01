import { useEffect, useState, useRef } from 'react';
import { ConfigProvider, message } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import AppLayout from './components/layout/AppLayout';
import TopBar from './components/layout/TopBar';
import StatsBar from './components/layout/StatsBar';
import SidebarLeft from './components/layout/SidebarLeft';
import SidebarRight from './components/layout/SidebarRight';
import RequirementInput from './components/workflow/RequirementInput';
import WorkflowPanel from './components/workflow/WorkflowPanel';
import TaskKanban from './components/task/TaskKanban';
import TaskDetailModal from './components/task/TaskDetailModal';
import BugCreateModal from './components/task/BugCreateModal';
import DocumentManager from './components/documents/DocumentManager';
import AddRoleModal from './components/role/AddRoleModal';
import ModelConfigDrawer from './components/settings/ModelConfigDrawer';
import { useCompanyStore } from './store/companyStore';
import { useTaskStore } from './store/taskStore';
import { useLogStore } from './store/logStore';
import { useBugStore } from './store/bugStore';
import { useWebSocket } from './hooks/useWebSocket';
import { workflowApi } from './api/workflow';
import theme from './styles/theme';

export default function App() {
  const {
    companies, currentCompanyId, companyRoles, agents,
    fetchCompanies, selectCompany, createCompany, updateCompanyWorkdir,
    deleteCompany, updateCompany, addRole, updateInstanceCount, removeRole, fetchAgents,
    syncRolesFromFiles,
  } = useCompanyStore();

  const {
    tasks, workflowState,
    fetchTasks, fetchWorkflowState,
    approveWorkflow, rejectWorkflow, startExecution,
    cancelWorkflow, cancelTask, resetTask,
    resumeWorkflow, resolveConflicts, submitTaskFeedback,
  } = useTaskStore();

  const { logs, clearLogs, addLog } = useLogStore();
  const { createBugTask } = useBugStore();
  const [clickedTask, setClickedTask] = useState<(typeof tasks)[number] | null>(null);
  const [bugModalOpen, setBugModalOpen] = useState(false);
  const [bugTargetTask, setBugTargetTask] = useState<(typeof tasks)[number] | null>(null);
  const [addRoleOpen, setAddRoleOpen] = useState(false);
  const [modelConfigOpen, setModelConfigOpen] = useState(false);

  useWebSocket(currentCompanyId);

  // Initial load
  useEffect(() => {
    fetchCompanies();
  }, [fetchCompanies]);

  // Auto-select first company when companies load and none is selected
  useEffect(() => {
    if (companies.length > 0 && !currentCompanyId) {
      selectCompany(companies[0].id);
    }
  }, [companies, currentCompanyId, selectCompany]);

  const stage = workflowState?.stage || 'idle';
  const currentCompany = companies.find((c) => c.id === currentCompanyId);
  const currentWorkdir = currentCompany?.workdir || '/workspace/default';

  // When company changes, fetch tasks + workflow
  useEffect(() => {
    if (currentCompanyId) {
      fetchTasks(currentCompanyId);
      fetchWorkflowState(currentCompanyId);
    } else {
      useTaskStore.setState({ tasks: [], workflowState: null });
    }
  }, [currentCompanyId, fetchTasks, fetchWorkflowState]);

  // Poll workflow state and tasks during active stages
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  useEffect(() => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
    const activeStages = ['draft', 'analyzing', 'awaiting_review', 'decomposing', 'executing', 'approved', 'decomposed', 'cancelled', 'failed', 'conflict_review'];
    if (currentCompanyId && activeStages.includes(stage)) {
      pollRef.current = setInterval(() => {
        useTaskStore.getState().fetchWorkflowState(currentCompanyId);
        useTaskStore.getState().fetchTasks(currentCompanyId);
        if (currentCompanyId) fetchAgents(currentCompanyId);
      }, 3000);
    }
    return () => {
      if (pollRef.current) {
        clearInterval(pollRef.current);
        pollRef.current = null;
      }
    };
  }, [currentCompanyId, stage]);

  const handleSubmitRequirement = async (text: string) => {
    if (!currentCompanyId) return;
    try {
      // Update company requirement, then start analysis
      await updateCompany(currentCompanyId, { requirement: text });
      addLog({ level: 'info', message: `需求已提交: ${text.slice(0, 50)}...`, timestamp: new Date().toISOString() });
      await workflowApi.startAnalysis(currentCompanyId);
      addLog({ level: 'info', message: 'AI 分析已启动...', timestamp: new Date().toISOString() });
    } catch {
      message.error('提交需求失败');
    }
  };

  const handleApprove = async () => {
    if (!currentCompanyId) return;
    try {
      await approveWorkflow(currentCompanyId);
      addLog({ level: 'info', message: '审核已通过', timestamp: new Date().toISOString() });
    } catch {
      message.error('审核操作失败');
    }
  };

  const handleReject = async () => {
    if (!currentCompanyId) return;
    try {
      await rejectWorkflow(currentCompanyId);
      addLog({ level: 'warn', message: '审核已驳回', timestamp: new Date().toISOString() });
    } catch {
      message.error('驳回操作失败');
    }
  };

  const handleStartExecution = async () => {
    if (!currentCompanyId) return;
    try {
      await startExecution(currentCompanyId);
      addLog({ level: 'info', message: '自动化开发已启动', timestamp: new Date().toISOString() });
    } catch {
      message.error('启动执行失败');
    }
  };

  const handleCancelWorkflow = async () => {
    if (!currentCompanyId) return;
    try {
      await cancelWorkflow(currentCompanyId);
      addLog({ level: 'warn', message: '工作流已中断', timestamp: new Date().toISOString() });
      // 立即刷新任务和工作流状态，确保 UI 同步
      fetchTasks(currentCompanyId);
      fetchWorkflowState(currentCompanyId);
    } catch {
      message.error('中断执行失败');
    }
  };

  const handleResumeWorkflow = async () => {
    if (!currentCompanyId) return;
    try {
      await resumeWorkflow(currentCompanyId);
      addLog({ level: 'info', message: '工作流已恢复执行', timestamp: new Date().toISOString() });
    } catch {
      message.error('恢复执行失败');
    }
  };

  const handleResolveConflicts = async () => {
    if (!currentCompanyId) return;
    try {
      await resolveConflicts(currentCompanyId);
      addLog({ level: 'info', message: '冲突已处理，继续执行', timestamp: new Date().toISOString() });
    } catch {
      message.error('处理冲突失败');
    }
  };

  const handleCancelTask = async (taskId: string) => {
    if (!currentCompanyId) return;
    try {
      await cancelTask(taskId, currentCompanyId);
      addLog({ level: 'warn', message: '任务已取消', timestamp: new Date().toISOString() });
    } catch {
      message.error('取消任务失败');
    }
  };

  const handleResetTask = async (taskId: string) => {
    if (!currentCompanyId) return;
    try {
      await resetTask(taskId, currentCompanyId);
      addLog({ level: 'info', message: '任务已重新启用', timestamp: new Date().toISOString() });
    } catch {
      message.error('重新启用任务失败');
    }
  };

  const handleTaskFeedback = async (taskId: string, feedback: string) => {
    if (!currentCompanyId) return;
    try {
      await submitTaskFeedback(taskId, feedback);
      addLog({ level: 'info', message: '任务反馈已提交', timestamp: new Date().toISOString() });
      setClickedTask(null);
    } catch {
      message.error('提交反馈失败');
    }
  };

  const handleAddRole = () => {
    setAddRoleOpen(true);
  };

  const handleReportBug = (task: NonNullable<typeof clickedTask>) => {
    setBugTargetTask(task);
    setBugModalOpen(true);
  };

  const handleCreateBugTask = async (data: { parent_task_id: string; description: string; severity?: string; impact_files?: string[]; findings?: string[] }) => {
    if (!currentCompanyId) return false;
    const result = await createBugTask(currentCompanyId, {
      ...data,
      severity: (data.severity as 'critical' | 'warning' | 'info') || 'critical',
    });
    return result !== null;
  };

  const handleSelectRole = (roleId: string) => {
    if (!currentCompanyId) return;
    addRole(currentCompanyId, roleId).catch(() => message.error('添加角色失败'));
  };

  return (
    <ConfigProvider theme={theme} locale={zhCN}>
      <AppLayout
        topBar={
          <TopBar
            companies={companies}
            currentCompanyId={currentCompanyId}
            onSelectCompany={selectCompany}
            onCreateCompany={(name) => createCompany(name)}
            workdir={currentWorkdir}
            onUpdateWorkdir={updateCompanyWorkdir}
            onOpenSettings={() => setModelConfigOpen(true)}
            onDeleteProject={(companyId) => deleteCompany(companyId)}
          />
        }
        statsBar={
          currentCompanyId && (
            <StatsBar
              agents={agents}
              tasks={tasks}
              projectCreatedAt={currentCompany?.created_at}
              stage={stage}
              onPollAgents={() => fetchAgents(currentCompanyId)}
              onCancelWorkflow={handleCancelWorkflow}
            />
          )
        }
        sidebarLeft={
          <SidebarLeft
            roleRequirements={workflowState?.role_requirements || null}
            roles={companyRoles.map((cr) => ({
              id: cr.id,
              role_id: cr.role_id,
              display_name: cr.role?.display_name || cr.role_id,
              role_key: cr.role?.role_key || '',
              model_name: cr.role?.model_name || '',
              instance_count: cr.instance_count,
            }))}
            onAddRole={handleAddRole}
            onRemoveRole={(id) => currentCompanyId && removeRole(currentCompanyId, id)}
            onChangeInstance={(id, delta) => currentCompanyId && updateInstanceCount(currentCompanyId, id, delta)}
            onSyncRoles={(force) => syncRolesFromFiles(force)}
          />
        }
        sidebarRight={<SidebarRight logs={logs} onClearLogs={clearLogs} />}
      >
        <RequirementInput
          onSubmit={handleSubmitRequirement}
          disabled={!currentCompanyId || stage === 'analyzing' || stage === 'executing' || stage === 'decomposing'}
        />
        {currentCompanyId && (
          <>
            <WorkflowPanel
              stage={stage}
              analysisReport={workflowState?.analysis_report || null}
              failureReason={workflowState?.failure_reason || null}
              onApprove={handleApprove}
              onReject={handleReject}
              onStartExecution={handleStartExecution}
              onCancel={handleCancelWorkflow}
              onResume={handleResumeWorkflow}
              onResolveConflicts={handleResolveConflicts}
              companyId={currentCompanyId}
            />
            <DocumentManager companyId={currentCompanyId} />
            <TaskKanban
              tasks={tasks}
              onTaskClick={(task) => setClickedTask(task)}
              onCancelTask={handleCancelTask}
              onResetTask={handleResetTask}
              onTaskFeedback={(taskId) => {
                const task = tasks.find((t) => t.id === taskId);
                if (task) setClickedTask(task);
              }}
            />
          </>
        )}
        {!currentCompanyId && (
          <div style={{ textAlign: 'center', color: '#94a3b8', marginTop: 60, fontSize: 14 }}>
            请先点击左上角 + 按钮创建一个项目
          </div>
        )}
        <TaskDetailModal
          open={!!clickedTask}
          task={clickedTask}
          companyId={currentCompanyId}
          onClose={() => setClickedTask(null)}
          onSubmitFeedback={handleTaskFeedback}
          onReportBug={handleReportBug}
        />
        <BugCreateModal
          open={bugModalOpen}
          companyId={currentCompanyId || ''}
          tasks={tasks}
          onClose={() => { setBugModalOpen(false); setBugTargetTask(null); }}
          onSubmit={handleCreateBugTask}
        />
        <AddRoleModal
          open={addRoleOpen}
          existingRoleIds={companyRoles.map((cr) => cr.role_id)}
          onClose={() => setAddRoleOpen(false)}
          onSelect={handleSelectRole}
        />
        <ModelConfigDrawer
          open={modelConfigOpen}
          onClose={() => setModelConfigOpen(false)}
        />
      </AppLayout>
    </ConfigProvider>
  );
}
