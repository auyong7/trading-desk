import { create } from "zustand";
import { api } from "../api/client";
import { isValidTicker } from "../lib/ticker";

interface WatchlistState {
  lists: Record<string, string[]>;
  active: string;
  loaded: boolean;
  load: () => Promise<void>;
  setActive: (name: string) => void;
  createList: (name: string) => void;
  deleteList: (name: string) => void;
  addSymbol: (symbol: string) => void;
  removeSymbol: (symbol: string) => void;
  reorderSymbols: (orderedSymbols: string[]) => void;
}

// Pre-backend-persistence versions of this store kept lists only in
// localStorage under this key (zustand's `persist` middleware), which
// didn't survive a browser data wipe — that's the bug this migration
// recovers from. One-shot: whatever's still sitting there (if anything) is
// merged into the server on the first load() and the key is then removed,
// so this only ever runs once per browser.
const _LEGACY_STORAGE_KEY = "tp-watchlists";
const _SEEDED_DEFAULT_SYMBOLS = ["SPY", "AAPL"];

function _readLegacyLists(): Record<string, string[]> | null {
  let raw: string | null;
  try {
    raw = localStorage.getItem(_LEGACY_STORAGE_KEY);
    localStorage.removeItem(_LEGACY_STORAGE_KEY);
  } catch {
    return null; // storage inaccessible (private mode, disabled, etc.)
  }
  if (!raw) return null;
  try {
    const lists = JSON.parse(raw)?.state?.lists;
    return lists && typeof lists === "object" ? lists : null;
  } catch {
    return null;
  }
}

/** Merge any leftover legacy-localStorage lists into what the server
 * returned, pushing net-new lists/symbols to the backend so they're
 * durable from here on. Returns null when there's nothing worth migrating
 * (no legacy data, or it's just the server's own auto-seeded Default). */
async function migrateLegacyLocalStorage(
  serverLists: Record<string, string[]>,
): Promise<Record<string, string[]> | null> {
  const legacy = _readLegacyLists();
  if (!legacy) return null;

  const names = Object.keys(legacy);
  const isJustSeededDefault = names.length === 1 && names[0] === "Default"
    && (legacy.Default ?? []).every((s) => _SEEDED_DEFAULT_SYMBOLS.includes(s));
  if (isJustSeededDefault) return null;

  const merged: Record<string, string[]> = { ...serverLists };
  for (const [name, symbols] of Object.entries(legacy)) {
    if (!merged[name]) {
      await api.post("/data/watchlists", { name }).catch(() => undefined);
      merged[name] = [];
    }
    for (const sym of symbols) {
      if (merged[name].includes(sym)) continue;
      await api.post(`/data/watchlists/${encodeURIComponent(name)}/symbols`, { symbol: sym })
        .catch(() => undefined);
      merged[name].push(sym);
    }
  }
  return merged;
}

/** Lists and their symbols are stored server-side (GET/POST/DELETE
 * /data/watchlists...) so they survive a browser data wipe, not just in
 * this store. Every mutation below updates local state immediately for a
 * responsive UI, then fires the matching backend call in the background;
 * a failed sync just means the next full load() will reconcile it. */
export const useWatchlists = create<WatchlistState>()((set, get) => ({
  lists: {},
  active: "",
  loaded: false,
  load: async () => {
    if (get().loaded) return;
    try {
      const { lists: serverLists } = await api.get<{ lists: Record<string, string[]> }>("/data/watchlists");
      const lists = (await migrateLegacyLocalStorage(serverLists)) ?? serverLists;
      const names = Object.keys(lists);
      const active = names.includes(get().active) ? get().active : (names[0] ?? "");
      set({ lists, active, loaded: true });
    } catch {
      // best-effort — pages render an empty-list state rather than crash;
      // the next load() call (e.g. a route remount) retries.
    }
  },
  setActive: (name) => {
    if (get().lists[name]) set({ active: name });
  },
  createList: (name) => {
    const trimmed = name.trim();
    if (!trimmed || get().lists[trimmed]) return;
    set((s) => ({ lists: { ...s.lists, [trimmed]: [] }, active: trimmed }));
    api.post("/data/watchlists", { name: trimmed }).catch(() => undefined);
  },
  deleteList: (name) => {
    const lists = { ...get().lists };
    if (Object.keys(lists).length <= 1) return; // keep at least one list
    delete lists[name];
    const active = get().active === name ? Object.keys(lists)[0] : get().active;
    set({ lists, active });
    api.del(`/data/watchlists/${encodeURIComponent(name)}`).catch(() => undefined);
  },
  addSymbol: (symbol) => {
    const sym = symbol.trim().toUpperCase();
    if (!isValidTicker(sym)) return;
    const active = get().active;
    const alreadyPresent = (get().lists[active] ?? []).includes(sym);
    if (alreadyPresent) return;
    set((s) => ({ lists: { ...s.lists, [active]: [...(s.lists[active] ?? []), sym] } }));
    api.post(`/data/watchlists/${encodeURIComponent(active)}/symbols`, { symbol: sym })
      .catch(() => undefined);
  },
  removeSymbol: (symbol) => {
    const sym = symbol.trim().toUpperCase();
    const active = get().active;
    const wasPresent = (get().lists[active] ?? []).includes(sym);
    if (!wasPresent) return;
    set((s) => ({
      lists: { ...s.lists, [active]: (s.lists[active] ?? []).filter((x) => x !== sym) },
    }));
    api.del(`/data/watchlists/${encodeURIComponent(active)}/symbols/${encodeURIComponent(sym)}`)
      .catch(() => undefined);
  },
  reorderSymbols: (orderedSymbols) => {
    const active = get().active;
    set((s) => ({ lists: { ...s.lists, [active]: orderedSymbols } }));
    api.put(`/data/watchlists/${encodeURIComponent(active)}/symbols/reorder`, { symbols: orderedSymbols })
      .catch(() => undefined);
  },
}));
