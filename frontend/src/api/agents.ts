import client from './client';

export interface Agent {
  id: string;
  company_role_id: string;
  instance_index: number;
  status: string;
  current_task_id: string | null;
  role_key: string;
  display_name: string;
}

export interface Role {
  id: string;
  role_key: string;
  display_name: string;
  system_prompt: string;
  model_provider: string;
  model_name: string;
  temperature: number;
  max_instances: number;
  tools: string[];
  is_preset: boolean;
  api_base: string;
  api_key: string;
  created_at: string;
}

export interface CompanyRole {
  id: string;
  company_id: string;
  role_id: string;
  instance_count: number;
  role?: Role;
}

export interface RoleFormData {
  role_key: string;
  display_name: string;
  system_prompt?: string;
  model_provider?: string;
  model_name?: string;
  temperature?: number;
  max_instances?: number;
  tools?: string[];
  api_base?: string;
  api_key?: string;
}

export interface RoleUpdateData {
  display_name?: string;
  system_prompt?: string;
  model_provider?: string;
  model_name?: string;
  temperature?: number;
  max_instances?: number;
  tools?: string[];
  api_base?: string;
  api_key?: string;
}

export const agentsApi = {
  list: (companyId: string) => client.get<Agent[]>(`/companies/${companyId}/agents`),
};

export const rolesApi = {
  list: () => client.get<Role[]>('/roles'),
  create: (data: RoleFormData) => client.post<Role>('/roles', data),
  update: (id: string, data: RoleUpdateData) => client.put<Role>(`/roles/${id}`, data),
  remove: (id: string) => client.delete(`/roles/${id}`),
  syncFromFiles: (force: boolean = false) => client.post<{ synced: number; force: boolean }>(`/roles/sync-from-files?force=${force}`),
};

export const companyRolesApi = {
  list: (companyId: string) => client.get<CompanyRole[]>(`/companies/${companyId}/roles`),
  add: (companyId: string, roleId: string, instanceCount: number = 1) =>
    client.post<CompanyRole>(`/companies/${companyId}/roles`, { role_id: roleId, instance_count: instanceCount }),
  update: (companyId: string, companyRoleId: string, instanceCount: number) =>
    client.put<CompanyRole>(`/companies/${companyId}/roles/${companyRoleId}`, { instance_count: instanceCount }),
  remove: (companyId: string, companyRoleId: string) =>
    client.delete(`/companies/${companyId}/roles/${companyRoleId}`),
};

export interface ToolCategory {
  categories: string[];
  tools: Record<string, string[]>;
}

export const toolsApi = {
  listCategories: () => client.get<ToolCategory>('/tools/categories'),
};
