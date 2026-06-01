import { describe, it, expect, vi } from 'vitest';
import axios from 'axios';

// We test the API module structure and interface exports

describe('API client module', () => {
  it('exports a configured axios client', async () => {
    const client = (await import('../client')).default;
    expect(client).toBeDefined();
    expect(client.defaults.baseURL).toBe('/api');
    expect(client.defaults.headers['Content-Type']).toBe('application/json');
  });
});

describe('companiesApi', () => {
  it('has correct endpoints', async () => {
    const { companiesApi } = await import('../companies');
    expect(companiesApi.list).toBeDefined();
    expect(companiesApi.get).toBeDefined();
    expect(companiesApi.create).toBeDefined();
    expect(companiesApi.update).toBeDefined();
    expect(companiesApi.delete).toBeDefined();
  });

  it('Company interface matches expected shape', async () => {
    const { Company } = await import('../companies');
    const company: Company = {
      id: '1',
      name: 'Test',
      description: 'desc',
      workdir: '/path',
      requirement: 'req',
      analysis_report: null,
      product_doc: null,
      status: 'draft',
      created_at: '2026-01-01',
      updated_at: '2026-01-01',
    };
    expect(company.id).toBe('1');
    expect(company.name).toBe('Test');
  });
});

describe('tasksApi', () => {
  it('has correct endpoints', async () => {
    const { tasksApi } = await import('../tasks');
    expect(tasksApi.list).toBeDefined();
    expect(tasksApi.get).toBeDefined();
    expect(tasksApi.update).toBeDefined();
    expect(tasksApi.dependencyGraph).toBeDefined();
    expect(tasksApi.cancel).toBeDefined();
    expect(tasksApi.reset).toBeDefined();
    expect(tasksApi.submitFeedback).toBeDefined();
  });

  it('Task interface matches expected shape', async () => {
    const { Task } = await import('../tasks');
    const task: Task = {
      id: '1',
      company_id: '1',
      name: 'Design DB',
      description: 'Design database schema',
      status: 'pending',
      role_key: 'backend_dev',
      assigned_agent_id: null,
      result: null,
      error_message: null,
      priority: 0,
      iteration_count: 0,
      retry_count: 0,
      max_retries: 2,
      feedback: null,
      created_at: '2026-01-01',
      depends_on: [],
    };
    expect(task.role_key).toBe('backend_dev');
    expect(task.depends_on).toEqual([]);
  });
});

describe('workflowApi', () => {
  it('has correct endpoints', async () => {
    const { workflowApi } = await import('../workflow');
    expect(workflowApi.getState).toBeDefined();
    expect(workflowApi.startAnalysis).toBeDefined();
    expect(workflowApi.approve).toBeDefined();
    expect(workflowApi.reject).toBeDefined();
    expect(workflowApi.cancel).toBeDefined();
    expect(workflowApi.resume).toBeDefined();
    expect(workflowApi.resolveConflicts).toBeDefined();
    expect(workflowApi.updateRequirement).toBeDefined();
    expect(workflowApi.updateAnalysisReport).toBeDefined();
    expect(workflowApi.listVersions).toBeDefined();
  });

  it('WorkflowState interface matches expected shape', async () => {
    const { WorkflowState } = await import('../workflow');
    const state: WorkflowState = {
      company_id: '1',
      stage: 'analyzing',
      analysis_report: null,
      product_doc: null,
      review_approved: false,
      errors: {},
      failure_reason: null,
    };
    expect(state.stage).toBe('analyzing');
    expect(state.errors).toEqual({});
  });
});

describe('agentsApi', () => {
  it('has correct endpoints', async () => {
    const { agentsApi, rolesApi, companyRolesApi, toolsApi } = await import('../agents');
    expect(agentsApi.list).toBeDefined();
    expect(rolesApi.list).toBeDefined();
    expect(rolesApi.create).toBeDefined();
    expect(rolesApi.update).toBeDefined();
    expect(rolesApi.remove).toBeDefined();
    expect(companyRolesApi.list).toBeDefined();
    expect(companyRolesApi.add).toBeDefined();
    expect(companyRolesApi.update).toBeDefined();
    expect(companyRolesApi.remove).toBeDefined();
    expect(toolsApi.listCategories).toBeDefined();
  });
});
