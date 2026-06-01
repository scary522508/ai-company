import { create } from 'zustand';
import { companiesApi, type Company, documentsApi, type Document } from '../api/companies';
import { companyRolesApi, agentsApi, rolesApi, type CompanyRole, type Agent } from '../api/agents';
import { useLogStore } from './logStore';
import { useTaskStore } from './taskStore';

interface CompanyItem {
  id: string;
  name: string;
  workdir: string;
  requirement: string;
  status: string;
  analysis_report: string | null;
  created_at: string;
}

interface CompanyStore {
  companies: CompanyItem[];
  currentCompanyId: string | null;
  companyRoles: CompanyRole[];
  agents: Agent[];
  documents: Document[];
  loading: boolean;
  fetchCompanies: () => Promise<void>;
  selectCompany: (id: string) => void;
  createCompany: (name: string, workdir?: string, requirement?: string) => Promise<void>;
  updateCompanyWorkdir: (companyId: string, workdir: string) => Promise<void>;
  fetchCompanyRoles: (companyId: string) => Promise<void>;
  addRole: (companyId: string, roleId: string) => Promise<void>;
  updateInstanceCount: (companyId: string, companyRoleId: string, delta: number) => Promise<void>;
  removeRole: (companyId: string, companyRoleId: string) => Promise<void>;
  fetchAgents: (companyId: string) => Promise<void>;
  deleteCompany: (companyId: string) => Promise<void>;
  updateCompany: (companyId: string, data: Partial<Company>) => Promise<void>;
  syncRolesFromFiles: (force?: boolean) => Promise<number>;
  fetchDocuments: (companyId: string) => Promise<void>;
  uploadDocument: (companyId: string, file: File, category?: string, description?: string) => Promise<void>;
  deleteDocument: (companyId: string, documentId: string) => Promise<void>;
}

export const useCompanyStore = create<CompanyStore>((set, get) => ({
  companies: [],
  currentCompanyId: null,
  companyRoles: [],
  agents: [],
  documents: [],
  loading: false,

  fetchCompanies: async () => {
    const res = await companiesApi.list();
    set({ companies: res.data.map((c) => ({
      id: c.id, name: c.name, workdir: c.workdir,
      requirement: c.requirement || '', status: c.status || 'draft',
      analysis_report: c.analysis_report, created_at: c.created_at,
    })) });
  },

  selectCompany: (id) => {
    set({ currentCompanyId: id });
    get().fetchCompanyRoles(id);
    get().fetchAgents(id);
    useLogStore.getState().clearLogs();
    useLogStore.getState().loadLogs(id);
  },

  createCompany: async (name, workdir = '', requirement = '') => {
    // 默认 workdir 为项目名称
    if (!workdir) workdir = name;
    const res = await companiesApi.create({ name, workdir, requirement });
    const company = res.data;
    set((s) => ({
      companies: [...s.companies, {
        id: company.id, name: company.name, workdir: company.workdir,
        requirement: company.requirement || '', status: company.status || 'draft',
        analysis_report: company.analysis_report, created_at: company.created_at,
      }],
    }));
    get().selectCompany(company.id);
  },

  updateCompanyWorkdir: async (companyId, workdir) => {
    await companiesApi.update(companyId, { workdir });
    set((s) => ({
      companies: s.companies.map((c) => (c.id === companyId ? { ...c, workdir } : c)),
    }));
  },

  updateCompany: async (companyId, data) => {
    await companiesApi.update(companyId, data);
    set((s) => ({
      companies: s.companies.map((c) => (c.id === companyId ? { ...c, ...data } : c)),
    }));
  },

  fetchCompanyRoles: async (companyId) => {
    const res = await companyRolesApi.list(companyId);
    set({ companyRoles: res.data });
  },

  addRole: async (companyId, roleId) => {
    const res = await companyRolesApi.add(companyId, roleId);
    set((s) => ({ companyRoles: [...s.companyRoles, res.data] }));
  },

  updateInstanceCount: async (companyId, companyRoleId, delta) => {
    const role = get().companyRoles.find((r) => r.id === companyRoleId);
    if (!role) return;
    const newCount = Math.max(0, role.instance_count + delta);
    const res = await companyRolesApi.update(companyId, companyRoleId, newCount);
    set((s) => ({
      companyRoles: s.companyRoles.map((r) => (r.id === companyRoleId ? { ...r, instance_count: res.data.instance_count } : r)),
    }));
    if (newCount === 0) {
      await get().removeRole(companyId, companyRoleId);
    }
  },

  removeRole: async (companyId, companyRoleId) => {
    await companyRolesApi.remove(companyId, companyRoleId);
    set((s) => ({ companyRoles: s.companyRoles.filter((r) => r.id !== companyRoleId) }));
  },

  fetchAgents: async (companyId) => {
    try {
      const res = await agentsApi.list(companyId);
      set({ agents: res.data });
    } catch {
      // 轮询失败时静默忽略
    }
  },

  updateAgentStatus: (agentId: string, status: string, currentTaskId: string | null, progress?: number) => {
    set((s) => ({
      agents: s.agents.map((a) =>
        a.id === agentId
          ? { ...a, status, current_task_id: currentTaskId, progress: progress || undefined }
          : a
      ),
    }));
  },

  deleteCompany: async (companyId) => {
    await companiesApi.delete(companyId);
    // 立即清空所有关联 store 数据，避免闪现已删除项目的数据
    useTaskStore.setState({ tasks: [], workflowState: null });
    useLogStore.getState().clearLogs();
    set((s) => {
      const next = s.companies.filter((c) => c.id !== companyId);
      const switched = s.currentCompanyId === companyId;
      const newId = switched
        ? (next.length > 0 ? next[0].id : null)
        : s.currentCompanyId;
      return {
        companies: next,
        currentCompanyId: newId,
        // 切换项目时清空 roles 和 agents，等 effect 重新加载
        ...(switched ? { companyRoles: [], agents: [] } : {}),
      };
    });
  },

  syncRolesFromFiles: async (force = false) => {
    const res = await rolesApi.syncFromFiles(force);
    // 刷新当前项目的角色列表
    const companyId = get().currentCompanyId;
    if (companyId) {
      await get().fetchCompanyRoles(companyId);
    }
    return res.data.synced;
  },

  fetchDocuments: async (companyId: string) => {
    try {
      const res = await documentsApi.list(companyId);
      set({ documents: res.data || [] });
    } catch {
      set({ documents: [] });
    }
  },

  uploadDocument: async (companyId: string, file: File, category?: string, description?: string) => {
    await documentsApi.upload(companyId, file, category, description);
    await get().fetchDocuments(companyId);
  },

  deleteDocument: async (companyId: string, documentId: string) => {
    await documentsApi.delete(companyId, documentId);
    set((s) => ({ documents: s.documents.filter((d) => d.id !== documentId) }));
  },
}));
