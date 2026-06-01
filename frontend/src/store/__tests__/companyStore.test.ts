import { describe, it, expect, beforeEach, vi } from 'vitest';
import { vi as vitest } from 'vitest';

const { mockList, mockGet, mockCreate, mockUpdate, mockDelete,
        mockCompanyRolesList, mockCompanyRolesAdd, mockCompanyRolesUpdate,
        mockCompanyRolesRemove, mockAgentsList } = vitest.hoisted(() => {
  return {
    mockList: vi.fn(),
    mockGet: vi.fn(),
    mockCreate: vi.fn(),
    mockUpdate: vi.fn(),
    mockDelete: vi.fn(),
    mockCompanyRolesList: vi.fn(),
    mockCompanyRolesAdd: vi.fn(),
    mockCompanyRolesUpdate: vi.fn(),
    mockCompanyRolesRemove: vi.fn(),
    mockAgentsList: vi.fn(),
  };
});

// Paths are relative to the SOURCE file (src/store/companyStore.ts), not the test file
vi.mock('../../api/companies', () => ({
  companiesApi: {
    list: mockList,
    get: mockGet,
    create: mockCreate,
    update: mockUpdate,
    delete: mockDelete,
  },
}));

vi.mock('../../api/agents', () => ({
  agentsApi: { list: mockAgentsList },
  companyRolesApi: {
    list: mockCompanyRolesList,
    add: mockCompanyRolesAdd,
    update: mockCompanyRolesUpdate,
    remove: mockCompanyRolesRemove,
  },
}));

import { useCompanyStore } from '../companyStore';

describe('companyStore', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useCompanyStore.setState({
      companies: [],
      currentCompanyId: null,
      companyRoles: [],
      agents: [],
      loading: false,
    });
  });

  it('initializes with default state', () => {
    const state = useCompanyStore.getState();
    expect(state.companies).toEqual([]);
    expect(state.currentCompanyId).toBeNull();
    expect(state.companyRoles).toEqual([]);
    expect(state.agents).toEqual([]);
  });

  it('fetchCompanies calls API and updates state', async () => {
    mockList.mockResolvedValue({
      data: [
        {
          id: '1', name: 'Project A', workdir: '/a', requirement: 'Build A',
          status: 'draft', analysis_report: null, created_at: '2026-01-01',
        },
      ],
    });

    await useCompanyStore.getState().fetchCompanies();
    expect(mockList).toHaveBeenCalledOnce();
    const { companies } = useCompanyStore.getState();
    expect(companies).toHaveLength(1);
    expect(companies[0].name).toBe('Project A');
    expect(companies[0].id).toBe('1');
  });

  it('selectCompany sets currentCompanyId', () => {
    mockCompanyRolesList.mockResolvedValue({ data: [] });
    mockAgentsList.mockResolvedValue({ data: [] });

    useCompanyStore.getState().selectCompany('123');
    expect(useCompanyStore.getState().currentCompanyId).toBe('123');
  });

  it('createCompany adds to list and selects', async () => {
    mockCreate.mockResolvedValue({
      data: {
        id: '99', name: 'New Project', workdir: '/new',
        requirement: 'Build new', status: 'draft',
        analysis_report: null, created_at: '2026-01-01',
      },
    });
    mockCompanyRolesList.mockResolvedValue({ data: [] });
    mockAgentsList.mockResolvedValue({ data: [] });

    await useCompanyStore.getState().createCompany('New Project', '/new', 'Build new');
    expect(mockCreate).toHaveBeenCalledWith({
      name: 'New Project',
      workdir: '/new',
      requirement: 'Build new',
    });
    const { companies, currentCompanyId } = useCompanyStore.getState();
    expect(companies).toHaveLength(1);
    expect(currentCompanyId).toBe('99');
  });

  it('deleteCompany removes from list', async () => {
    mockDelete.mockResolvedValue({});
    useCompanyStore.setState({
      companies: [
        { id: '1', name: 'A', workdir: '/a', requirement: '', status: 'draft', analysis_report: null, created_at: 'T' },
        { id: '2', name: 'B', workdir: '/b', requirement: '', status: 'draft', analysis_report: null, created_at: 'T' },
      ],
      currentCompanyId: '1',
    });

    await useCompanyStore.getState().deleteCompany('1');
    const { companies, currentCompanyId } = useCompanyStore.getState();
    expect(companies).toHaveLength(1);
    expect(companies[0].id).toBe('2');
    expect(currentCompanyId).toBe('2');
  });

  it('deleteCompany sets null when no companies left', async () => {
    mockDelete.mockResolvedValue({});
    useCompanyStore.setState({
      companies: [
        { id: '1', name: 'Only', workdir: '/o', requirement: '', status: 'draft', analysis_report: null, created_at: 'T' },
      ],
      currentCompanyId: '1',
    });

    await useCompanyStore.getState().deleteCompany('1');
    expect(useCompanyStore.getState().companies).toHaveLength(0);
    expect(useCompanyStore.getState().currentCompanyId).toBeNull();
  });

  it('fetchCompanyRoles updates companyRoles', async () => {
    mockCompanyRolesList.mockResolvedValue({
      data: [{ id: '1', instance_count: 2 }],
    });

    await useCompanyStore.getState().fetchCompanyRoles('1');
    expect(useCompanyStore.getState().companyRoles).toHaveLength(1);
  });

  it('fetchAgents updates agents', async () => {
    mockAgentsList.mockResolvedValue({
      data: [{ id: '1', status: 'idle' }],
    });

    await useCompanyStore.getState().fetchAgents('1');
    expect(useCompanyStore.getState().agents).toHaveLength(1);
  });

  it('updateCompany updates matching company', async () => {
    mockUpdate.mockResolvedValue({});
    useCompanyStore.setState({
      companies: [
        { id: '1', name: 'Old', workdir: '/a', requirement: '', status: 'draft', analysis_report: null, created_at: 'T' },
        { id: '2', name: 'Other', workdir: '/b', requirement: '', status: 'draft', analysis_report: null, created_at: 'T' },
      ],
    });

    await useCompanyStore.getState().updateCompany('1', { name: 'Updated' });
    const companies = useCompanyStore.getState().companies;
    expect(companies[0].name).toBe('Updated');
    expect(companies[1].name).toBe('Other');
  });
});
