import { describe, it, expect, beforeEach, vi } from 'vitest';
import { vi as vitest } from 'vitest';

const { mockTasksList, mockTaskGet, mockTaskUpdate, mockTaskCancel,
        mockTaskReset, mockTaskFeedback, mockDepGraph,
        mockWorkflowGetState, mockWorkflowApprove, mockWorkflowReject,
        mockWorkflowStartExecution, mockWorkflowCancel, mockWorkflowResume,
        mockWorkflowResolveConflicts, mockWorkflowUpdateRequirement,
        mockWorkflowUpdateAnalysisReport, mockWorkflowListVersions } = vitest.hoisted(() => ({
  mockTasksList: vi.fn(),
  mockTaskGet: vi.fn(),
  mockTaskUpdate: vi.fn(),
  mockTaskCancel: vi.fn(),
  mockTaskReset: vi.fn(),
  mockTaskFeedback: vi.fn(),
  mockDepGraph: vi.fn(),
  mockWorkflowGetState: vi.fn(),
  mockWorkflowApprove: vi.fn(),
  mockWorkflowReject: vi.fn(),
  mockWorkflowStartExecution: vi.fn(),
  mockWorkflowCancel: vi.fn(),
  mockWorkflowResume: vi.fn(),
  mockWorkflowResolveConflicts: vi.fn(),
  mockWorkflowUpdateRequirement: vi.fn(),
  mockWorkflowUpdateAnalysisReport: vi.fn(),
  mockWorkflowListVersions: vi.fn(),
}));

// Paths relative to source file (src/store/taskStore.ts), not the test file
vi.mock('../../api/tasks', () => ({
  tasksApi: {
    list: mockTasksList,
    get: mockTaskGet,
    update: mockTaskUpdate,
    cancel: mockTaskCancel,
    reset: mockTaskReset,
    submitFeedback: mockTaskFeedback,
    dependencyGraph: mockDepGraph,
  },
}));

vi.mock('../../api/workflow', () => ({
  workflowApi: {
    getState: mockWorkflowGetState,
    startAnalysis: vi.fn(),
    approve: mockWorkflowApprove,
    reject: mockWorkflowReject,
    startExecution: mockWorkflowStartExecution,
    cancel: mockWorkflowCancel,
    resume: mockWorkflowResume,
    resolveConflicts: mockWorkflowResolveConflicts,
    updateRequirement: mockWorkflowUpdateRequirement,
    updateAnalysisReport: mockWorkflowUpdateAnalysisReport,
    listVersions: mockWorkflowListVersions,
  },
}));

// Mock companyStore at top level
vi.mock('../companyStore', () => ({
  useCompanyStore: { getState: () => ({ currentCompanyId: 'company_1' }) },
}));

import { useTaskStore } from '../taskStore';

describe('taskStore', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useTaskStore.setState({
      tasks: [],
      workflowState: null,
      loading: false,
    });
  });

  it('initializes with default state', () => {
    const state = useTaskStore.getState();
    expect(state.tasks).toEqual([]);
    expect(state.workflowState).toBeNull();
  });

  it('fetchTasks updates tasks', async () => {
    mockTasksList.mockResolvedValue({
      data: [
        { id: '1', name: 'Task 1', status: 'pending', role_key: 'dev' },
      ],
    });

    await useTaskStore.getState().fetchTasks('company_1');
    expect(mockTasksList).toHaveBeenCalledWith('company_1');
    expect(useTaskStore.getState().tasks).toHaveLength(1);
  });

  it('fetchTasks with status filter', async () => {
    mockTasksList.mockResolvedValue({ data: [] });

    await useTaskStore.getState().fetchTasks('company_1');
    expect(mockTasksList).toHaveBeenCalledWith('company_1');
  });

  it('fetchWorkflowState updates workflowState', async () => {
    mockWorkflowGetState.mockResolvedValue({
      data: {
        company_id: '1',
        stage: 'analyzing',
        analysis_report: 'report',
        product_doc: null,
        review_approved: false,
        errors: {},
        failure_reason: null,
      },
    });

    await useTaskStore.getState().fetchWorkflowState('1');
    const { workflowState } = useTaskStore.getState();
    expect(workflowState).not.toBeNull();
    expect(workflowState!.stage).toBe('analyzing');
  });

  it('approveWorkflow calls API and refetches', async () => {
    mockWorkflowApprove.mockResolvedValue({});
    mockWorkflowGetState.mockResolvedValue({ data: { stage: 'approved', review_approved: true, errors: {} } });

    await useTaskStore.getState().approveWorkflow('1');
    expect(mockWorkflowApprove).toHaveBeenCalledWith('1');
    expect(mockWorkflowGetState).toHaveBeenCalledWith('1');
  });

  it('rejectWorkflow calls API and refetches', async () => {
    mockWorkflowReject.mockResolvedValue({});
    mockWorkflowGetState.mockResolvedValue({ data: { stage: 'idle', review_approved: false, errors: {} } });

    await useTaskStore.getState().rejectWorkflow('1');
    expect(mockWorkflowReject).toHaveBeenCalledWith('1');
  });

  it('cancelWorkflow calls API and refetches', async () => {
    mockWorkflowCancel.mockResolvedValue({});
    mockWorkflowGetState.mockResolvedValue({ data: { stage: 'cancelled', errors: {} } });

    await useTaskStore.getState().cancelWorkflow('1');
    expect(mockWorkflowCancel).toHaveBeenCalledWith('1');
  });

  it('resumeWorkflow calls API and refetches', async () => {
    mockWorkflowResume.mockResolvedValue({});
    mockWorkflowGetState.mockResolvedValue({ data: { stage: 'executing', errors: {} } });

    await useTaskStore.getState().resumeWorkflow('1');
    expect(mockWorkflowResume).toHaveBeenCalledWith('1');
  });

  it('resolveConflicts calls API and refetches', async () => {
    mockWorkflowResolveConflicts.mockResolvedValue({});
    mockWorkflowGetState.mockResolvedValue({ data: { stage: 'executing', errors: {} } });

    await useTaskStore.getState().resolveConflicts('1');
    expect(mockWorkflowResolveConflicts).toHaveBeenCalledWith('1');
  });

  it('cancelTask calls API and refetches', async () => {
    mockTaskCancel.mockResolvedValue({});
    mockTasksList.mockResolvedValue({ data: [] });

    await useTaskStore.getState().cancelTask('task_1', 'company_1');
    expect(mockTaskCancel).toHaveBeenCalledWith('task_1');
    expect(mockTasksList).toHaveBeenCalledWith('company_1');
  });

  it('resetTask calls API and refetches', async () => {
    mockTaskReset.mockResolvedValue({});
    mockTasksList.mockResolvedValue({ data: [] });

    await useTaskStore.getState().resetTask('task_1', 'company_1');
    expect(mockTaskReset).toHaveBeenCalledWith('task_1');
    expect(mockTasksList).toHaveBeenCalledWith('company_1');
  });

  it('submitTaskFeedback calls API', async () => {
    mockTaskFeedback.mockResolvedValue({});
    mockTasksList.mockResolvedValue({ data: [] });

    await useTaskStore.getState().submitTaskFeedback('task_1', 'Please fix this');
    expect(mockTaskFeedback).toHaveBeenCalledWith('task_1', 'Please fix this');
  });

  it('updateTaskFromWS updates matching task', () => {
    useTaskStore.setState({
      tasks: [
        { id: '1', name: 'Task 1', status: 'pending', role_key: 'dev' } as any,
        { id: '2', name: 'Task 2', status: 'pending', role_key: 'dev' } as any,
      ],
    });

    useTaskStore.getState().updateTaskFromWS({ task_id: '1', status: 'running', result: 'working' });
    const tasks = useTaskStore.getState().tasks;
    expect(tasks[0].status).toBe('running');
    expect(tasks[0].result).toBe('working');
    expect(tasks[1].status).toBe('pending');
  });

  it('setWorkflowStage updates stage', () => {
    useTaskStore.setState({
      workflowState: {
        company_id: '1',
        stage: 'idle',
        analysis_report: null,
        product_doc: null,
        review_approved: false,
        errors: {},
        failure_reason: null,
      },
    });

    useTaskStore.getState().setWorkflowStage('analyzing');
    expect(useTaskStore.getState().workflowState!.stage).toBe('analyzing');
  });

  it('setWorkflowStage handles null workflowState', () => {
    useTaskStore.setState({ workflowState: null });
    useTaskStore.getState().setWorkflowStage('analyzing');
    expect(useTaskStore.getState().workflowState).toBeNull();
  });

  it('fetchCompanyVersions returns data', async () => {
    mockWorkflowListVersions.mockResolvedValue({
      data: [{ id: '1', version: 1, requirement: 'v1' }],
    });

    const versions = await useTaskStore.getState().fetchCompanyVersions('1');
    expect(versions).toHaveLength(1);
    expect(mockWorkflowListVersions).toHaveBeenCalledWith('1');
  });
});
