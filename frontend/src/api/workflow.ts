import client from './client';

export interface TokenNodeStats {
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  llm_calls: number;
}

export interface WorkflowState {
  company_id: string;
  stage: string;
  analysis_report: string | null;
  product_doc: string | null;
  review_approved: boolean;
  errors: Record<string, string>;
  failure_reason: string | null;
  timing_stats: { nodes: Record<string, number>; total_ms: number } | null;
  token_stats: {
    nodes: Record<string, TokenNodeStats>;
    total_tokens: number;
    total_input_tokens: number;
    total_output_tokens: number;
    total_llm_calls: number;
  } | null;
  profile_stats: {
    spans: Record<string, { total_ms: number; calls: number; avg_ms: number; min_ms: number; max_ms: number }>;
    total_ms: number;
  } | null;
  role_requirements: { role_key: string; min_instances: number; reason: string }[] | null;
}

export interface CompanyVersion {
  id: string;
  company_id: string;
  version: number;
  requirement: string;
  change_summary: string | null;
  created_at: string;
}

export const workflowApi = {
  getState: (companyId: string) => client.get<WorkflowState>(`/companies/${companyId}/workflow`),
  startAnalysis: (companyId: string) => client.post(`/companies/${companyId}/analysis/start`),
  approve: (companyId: string) => client.post(`/companies/${companyId}/workflow/approve`),
  reject: (companyId: string) => client.post(`/companies/${companyId}/workflow/reject`),
  startExecution: (companyId: string) => client.post(`/companies/${companyId}/workflow/start-execution`),
  cancel: (companyId: string) => client.post(`/companies/${companyId}/workflow/cancel`),
  resume: (companyId: string) => client.post(`/companies/${companyId}/workflow/resume`),
  resolveConflicts: (companyId: string) => client.post(`/companies/${companyId}/workflow/resolve-conflicts`),
  updateRequirement: (companyId: string, data: { requirement: string; change_summary?: string; mode?: string }) =>
    client.put(`/companies/${companyId}/requirement`, data),
  updateAnalysisReport: (companyId: string, analysisReport: string) =>
    client.put(`/companies/${companyId}/analysis-report`, { analysis_report: analysisReport }),
  listVersions: (companyId: string) => client.get<CompanyVersion[]>(`/companies/${companyId}/versions`),
};
