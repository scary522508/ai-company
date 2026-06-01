import { create } from 'zustand';

export interface NodeTimingEvent {
  node: string;
  duration_ms: number;
  iteration: number;
  timestamp: string;
}

export interface ProfileSpan {
  total_ms: number;
  calls: number;
  avg_ms: number;
}

export interface TimingStats {
  nodes: Record<string, number>;
  total_ms: number;
}

interface TimingStore {
  liveEvents: NodeTimingEvent[];
  persistedStats: TimingStats | null;
  nodeProfiles: Record<string, Record<string, ProfileSpan>>;
  addNodeTiming: (event: NodeTimingEvent) => void;
  setPersistedStats: (stats: TimingStats | null) => void;
  addNodeProfile: (node: string, spans: Record<string, ProfileSpan>) => void;
  clearAll: () => void;
}

export const useTimingStore = create<TimingStore>((set) => ({
  liveEvents: [],
  persistedStats: null,
  nodeProfiles: {},
  addNodeTiming: (event) =>
    set((s) => ({ liveEvents: [...s.liveEvents, event] })),
  setPersistedStats: (stats) =>
    set({ persistedStats: stats, liveEvents: [], nodeProfiles: {} }),
  addNodeProfile: (node, spans) =>
    set((s) => ({
      nodeProfiles: { ...s.nodeProfiles, [node]: spans },
    })),
  clearAll: () => set({ liveEvents: [], persistedStats: null, nodeProfiles: {} }),
}));
