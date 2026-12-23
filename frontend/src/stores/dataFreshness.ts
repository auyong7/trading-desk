import { create } from "zustand";

/** Ephemeral (not persisted) freshness timestamps, keyed by a short source
 * id, so a widget that fetches its own data elsewhere (e.g.
 * SocialBuzzHeatmap) can share its "as of" timestamp with the page that
 * renders its Section header (Overview.tsx). Cleared per source on unmount
 * so navigating away drops its contribution instead of leaving a stale
 * reading behind. */
interface DataFreshnessState {
  timestamps: Record<string, string | null>;
  report: (source: string, iso: string | null) => void;
  clear: (source: string) => void;
}

export const useDataFreshness = create<DataFreshnessState>((set) => ({
  timestamps: {},
  report: (source, iso) =>
    set((s) => (s.timestamps[source] === iso ? s : { timestamps: { ...s.timestamps, [source]: iso } })),
  clear: (source) =>
    set((s) => {
      if (!(source in s.timestamps)) return s;
      const timestamps = { ...s.timestamps };
      delete timestamps[source];
      return { timestamps };
    }),
}));
