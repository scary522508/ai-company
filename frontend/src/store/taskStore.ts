import { create } from 'zustand';
import { tasksApi, type Task } from '../api/tasks';
import { workflowApi, type WorkflowState, type CompanyVersion } from '../api/workflow';

interface TaskStore {
  tasks: Task[];
  workflowState: WorkflowState | null;
  loading: boolean;

  fetchTasks: (companyId: string) => Promise<void>;
  fetchWorkflowState: (companyId: string) => Promise<void>;
  approveWorkflow: (companyId: string) => Promise<void>;
  rejectWorkflow: (companyId: string) => Promise<void>;
  startExecution: (companyId: string) => Promise<void>;
  cancelWorkflow: (companyId: string) => Promise<void>;
  resumeWorkflow: (companyId: string) => Promise<void>;
  resolveConflicts: (companyId: string) => Promise<void>;
  cancelTask: (taskId: string, companyId: string) => Promise<void>;
  resetTask: (taskId: string, companyId: string) => Promise<void>;
  submitTaskFeedback: (taskId: string, feedback: string) => Promise<void>;
  updateRequirement: (companyId: string, requirement: string, changeSummary?: string, mode?: string) => Promise<void>;
  fetchCompanyVersions: (companyId: string) => Promise<CompanyVersion[]>;
  updateTaskFromWS: (task: Partial<Task> & { task_id: string }) => void;
  setWorkflowStage: (stage: string) => void;
}

export const useTaskStore = create<TaskStore>((set, get) => ({
  tasks: [],
  workflowState: null,
  loading: false,

  fetchTasks: async (companyId) => {
    try {
      const res = await tasksApi.list(companyId);
      set({ tasks: res.data });
    } catch {
      // 轮询失败时静默忽略，避免 console 刷屏
    }
  },

  fetchWorkflowState: async (companyId) => {
    try {
      const res = await workflowApi.getState(companyId);
      set({ workflowState: res.data });
      // 同步节点耗时统计到 timingStore
      const { useTimingStore } = await import('./timingStore');
      useTimingStore.getState().setPersistedStats(res.data.timing_stats || null);
      // 同步 Token 消耗统计到 tokenStore
      const { useTokenStore } = await import('./tokenStore');
      useTokenStore.getState().setPersistedStats(res.data.token_stats || null);
      // 同步代码级性能剖析
      useTokenStore.getState().setPersistedProfile(res.data.profile_stats || null);
    } catch {
      // 轮询失败时静默忽略
    }
  },

  approveWorkflow: async (companyId) => {
    await workflowApi.approve(companyId);
    get().fetchWorkflowState(companyId);
  },

  rejectWorkflow: async (companyId) => {
    await workflowApi.reject(companyId);
    get().fetchWorkflowState(companyId);
  },

  startExecution: async (companyId) => {
    await workflowApi.startExecution(companyId);
    get().fetchWorkflowState(companyId);
  },

  cancelWorkflow: async (companyId) => {
    await workflowApi.cancel(companyId);
    get().fetchWorkflowState(companyId);
  },

  resumeWorkflow: async (companyId) => {
    await workflowApi.resume(companyId);
    get().fetchWorkflowState(companyId);
  },

  resolveConflicts: async (companyId) => {
    await workflowApi.resolveConflicts(companyId);
    get().fetchWorkflowState(companyId);
  },

  cancelTask: async (taskId, companyId) => {
    await tasksApi.cancel(taskId);
    get().fetchTasks(companyId);
  },

  resetTask: async (taskId, companyId) => {
    await tasksApi.reset(taskId);
    get().fetchTasks(companyId);
  },

  submitTaskFeedback: async (taskId, feedback) => {
    await tasksApi.submitFeedback(taskId, feedback);
    // Re-fetch tasks for current company
    const { useCompanyStore } = await import('./companyStore');
    const companyId = useCompanyStore.getState().currentCompanyId;
    if (companyId) get().fetchTasks(companyId);
  },

  updateRequirement: async (companyId, requirement, changeSummary, mode) => {
    await workflowApi.updateRequirement(companyId, {
      requirement,
      change_summary: changeSummary,
      mode,
    });
    get().fetchWorkflowState(companyId);
  },

  fetchCompanyVersions: async (companyId) => {
    const res = await workflowApi.listVersions(companyId);
    return res.data;
  },

  updateTaskFromWS: (task) => {
    set((s) => ({
      tasks: s.tasks.map((t) => (t.id === task.task_id ? { ...t, ...task } : t)),
    }));
  },

  setWorkflowStage: (stage) => {
    set((s) => ({
      workflowState: s.workflowState ? { ...s.workflowState, stage } : null,
    }));
  },
}));
