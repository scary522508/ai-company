import client from './client';

export interface Task {
  id: string;
  company_id: string;
  name: string;
  description: string | null;
  status: string;
  role_key: string;
  assigned_agent_id: string | null;
  result: string | null;
  error_message: string | null;
  priority: number;
  iteration_count: number;
  retry_count: number;
  max_retries: number;
  feedback: string | null;
  task_type?: string;
  parent_task_id?: string | null;
  execution_report?: Record<string, unknown> | null;
  quality_score?: Record<string, number> | null;
  open_findings?: Array<Record<string, unknown>> | null;
  started_at?: string | null;
  completed_at?: string | null;
  created_at: string;
  depends_on: string[];
}

export interface BugTaskCreateRequest {
  parent_task_id: string;
  description: string;
  severity?: 'critical' | 'warning' | 'info';
  impact_files?: string[];
  findings?: string[];
}

export interface BugTask {
  id: string;
  company_id: string;
  parent_task_id: string;
  parent_task_name: string | null;
  name: string;
  description: string | null;
  status: string;
  task_type: string;
  severity: string | null;
  impact_files: string[];
  findings: string[];
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface TaskLifecycle {
  task: Task;
  iterations: number;
  duration_ms: number | null;
  cost_usd: number | null;
  parent_task_name: string | null;
  child_bug_tasks: string[];
}

export interface FileImpactResponse {
  changed_file: string;
  affected_tasks: Array<{
    task_name: string;
    status: string;
    role_key: string;
    files_written: string[];
    files_edited: string[];
  }>;
  dependent_tasks: Array<{
    task_name: string;
    status: string;
    role_key: string;
  }>;
  suggested_actions: string[];
}

export interface FileImpactIndexEntry {
  file_path: string;
  task_names: string[];
  task_statuses: string[];
}

export const tasksApi = {
  list: (companyId: string, status?: string) =>
    client.get<Task[]>(`/companies/${companyId}/tasks`, { params: status ? { status } : {} }),
  get: (id: string) => client.get<Task>(`/tasks/${id}`),
  update: (id: string, data: Partial<Task>) =>
    client.put<Task>(`/tasks/${id}`, data),
  dependencyGraph: (companyId: string) =>
    client.get(`/companies/${companyId}/tasks/dependency-graph`),
  cancel: (id: string) => client.post(`/tasks/${id}/cancel`),
  reset: (id: string) => client.post(`/tasks/${id}/reset`),
  submitFeedback: (id: string, feedback: string) =>
    client.post(`/tasks/${id}/feedback`, { feedback }),
  // Bug 任务
  createBugTask: (companyId: string, data: BugTaskCreateRequest) =>
    client.post<BugTask>(`/companies/${companyId}/bug-tasks`, data),
  listBugTasks: (companyId: string) =>
    client.get<BugTask[]>(`/companies/${companyId}/bug-tasks`),
  getTaskLifecycle: (taskId: string) =>
    client.get<TaskLifecycle>(`/tasks/${taskId}/lifecycle`),
};

export const impactApi = {
  analyzeFile: (companyId: string, filePath: string) =>
    client.get<FileImpactResponse>(`/companies/${companyId}/impact/file`, { params: { path: filePath } }),
  analyzeBatch: (companyId: string, filePaths: string[]) =>
    client.post<FileImpactResponse[]>(`/companies/${companyId}/impact/batch`, { file_paths: filePaths }),
  getFileIndex: (companyId: string) =>
    client.get<FileImpactIndexEntry[]>(`/companies/${companyId}/impact/file-index`),
};
