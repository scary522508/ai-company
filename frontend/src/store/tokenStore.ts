import { create } from 'zustand';

export interface NodeTokenEvent {
  node: string;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  timestamp: string;
}

export interface TokenStats {
  nodes: Record<string, {
    input_tokens: number;
    output_tokens: number;
    total_tokens: number;
    llm_calls: number;
  }>;
  total_tokens: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_llm_calls: number;
}

export interface ProfileSpan {
  total_ms: number;
  calls: number;
  avg_ms: number;
  min_ms: number;
  max_ms: number;
}

export interface ProfileStats {
  spans: Record<string, ProfileSpan>;
  total_ms: number;
}

export function mergeProfileStats(base: ProfileStats | null, incoming: ProfileStats | null): ProfileStats | null {
  if (!base && !incoming) return null;
  if (!incoming) return base;
  if (!base) return incoming;
  const mergedSpans: Record<string, ProfileSpan> = {};
  for (const [name, span] of Object.entries(base.spans)) {
    mergedSpans[name] = { ...span };
  }
  for (const [name, span] of Object.entries(incoming.spans)) {
    const existing = mergedSpans[name];
    if (existing) {
      const totalMs = existing.total_ms + span.total_ms;
      const totalCalls = existing.calls + span.calls;
      mergedSpans[name] = {
        total_ms: totalMs,
        calls: totalCalls,
        avg_ms: Math.floor(totalMs / totalCalls),
        min_ms: Math.min(existing.min_ms, span.min_ms),
        max_ms: Math.max(existing.max_ms, span.max_ms),
      };
    } else {
      mergedSpans[name] = { ...span };
    }
  }
  return {
    spans: mergedSpans,
    total_ms: base.total_ms + incoming.total_ms,
  };
}

interface TokenStore {
  liveEvents: NodeTokenEvent[];
  persistedStats: TokenStats | null;
  persistedProfile: ProfileStats | null;
  liveProfile: ProfileStats | null;
  addNodeTokenUsage: (event: NodeTokenEvent) => void;
  setPersistedStats: (stats: TokenStats | null) => void;
  setPersistedProfile: (stats: ProfileStats | null) => void;
  setLiveProfile: (stats: ProfileStats) => void;
  clearAll: () => void;
}

export const useTokenStore = create<TokenStore>((set) => ({
  liveEvents: [],
  persistedStats: null,
  persistedProfile: null,
  liveProfile: null,
  addNodeTokenUsage: (event) =>
    set((s) => ({ liveEvents: [...s.liveEvents, event] })),
  setPersistedStats: (stats) =>
    set({ persistedStats: stats }),
  setPersistedProfile: (stats) =>
    set({ persistedProfile: stats }),
  setLiveProfile: (incoming) =>
    set((s) => ({ liveProfile: mergeProfileStats(s.liveProfile, incoming) })),
  clearAll: () => set({ liveEvents: [], persistedStats: null, persistedProfile: null, liveProfile: null }),
}));
