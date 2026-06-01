import client from './client';

export interface Company {
  id: string;
  name: string;
  description: string;
  workdir: string;
  requirement: string;
  analysis_report: string | null;
  product_doc: string | null;
  status: string;
  created_at: string;
  updated_at: string;
}

export const companiesApi = {
  list: () => client.get<Company[]>('/companies'),
  get: (id: string) => client.get<Company>(`/companies/${id}`),
  create: (data: { name: string; description?: string; workdir?: string; requirement?: string }) =>
    client.post<Company>('/companies', data),
  update: (id: string, data: Partial<Company>) =>
    client.put<Company>(`/companies/${id}`, data),
  delete: (id: string) => client.delete(`/companies/${id}`),
};

export interface PickDirectoryResult {
  path: string;
  error: string;
}

export const filesystemApi = {
  pickDirectory: (screenX?: number, screenY?: number, width?: number, height?: number) =>
    client.post<PickDirectoryResult>('/filesystem/pick-directory', {
      screen_x: screenX,
      screen_y: screenY,
      width,
      height,
    }),
};

export interface LogEntry {
  id: string;
  company_id: string;
  agent_id: string | null;
  task_id: string | null;
  level: string;
  message: string;
  created_at: string | null;
}

export const logsApi = {
  list: (companyId: string, options?: { taskId?: string; limit?: number }) => {
    const params = new URLSearchParams();
    if (options?.taskId) params.set('task_id', options.taskId);
    params.set('limit', String(options?.limit || 200));
    return client.get<LogEntry[]>(`/companies/${companyId}/logs?${params.toString()}`);
  },
};

// --- Documents ---

export interface Document {
  id: string;
  filename: string;
  original_name: string;
  content_type: string;
  size_bytes: number;
  file_path: string;
  category: string;
  description: string | null;
  version: number;
  created_at: string | null;
}

export const documentsApi = {
  list: (companyId: string) =>
    client.get<Document[]>(`/companies/${companyId}/documents`),
  upload: (companyId: string, file: File, category?: string, description?: string) => {
    const formData = new FormData();
    formData.append('file', file);
    if (category) formData.append('category', category);
    if (description) formData.append('description', description);
    return client.post<Document>(`/companies/${companyId}/documents`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
  },
  delete: (companyId: string, documentId: string) =>
    client.delete(`/companies/${companyId}/documents/${documentId}`),
  update: (companyId: string, documentId: string, data: { category?: string; description?: string }) =>
    client.put<Document>(`/companies/${companyId}/documents/${documentId}`, data),
};
