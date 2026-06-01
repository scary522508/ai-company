import { create } from 'zustand';
import { tasksApi, type BugTask, type BugTaskCreateRequest } from '../api/tasks';

interface BugStore {
  bugTasks: BugTask[];
  loading: boolean;
  fetchBugTasks: (companyId: string) => Promise<void>;
  createBugTask: (companyId: string, data: BugTaskCreateRequest) => Promise<BugTask | null>;
  addBugTaskFromWS: (task: Record<string, unknown>) => void;
  clearBugTasks: () => void;
}

export const useBugStore = create<BugStore>((set) => ({
  bugTasks: [],
  loading: false,

  fetchBugTasks: async (companyId: string) => {
    set({ loading: true });
    try {
      const res = await tasksApi.listBugTasks(companyId);
      set({ bugTasks: res.data || [], loading: false });
    } catch {
      set({ loading: false });
    }
  },

  createBugTask: async (companyId: string, data: BugTaskCreateRequest) => {
    try {
      const res = await tasksApi.createBugTask(companyId, data);
      const newTask = res.data;
      set((state) => ({
        bugTasks: [newTask, ...state.bugTasks],
      }));
      return newTask;
    } catch {
      return null;
    }
  },

  addBugTaskFromWS: (task: Record<string, unknown>) => {
    if (!task || typeof task.id !== 'string') return;
    const bugTask = task as unknown as BugTask;
    set((state) => {
      if (state.bugTasks.some((t) => t.id === bugTask.id)) return state;
      return { bugTasks: [bugTask, ...state.bugTasks] };
    });
  },

  clearBugTasks: () => set({ bugTasks: [], loading: false }),
}));
