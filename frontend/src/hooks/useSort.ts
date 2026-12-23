import { useMemo, useState } from "react";

export type SortDir = "asc" | "desc";

export interface Sort<T> {
  sorted: T[];
  sortKey: string | null;
  dir: SortDir;
  toggle: (key: string) => void;
}

/**
 * Client-side column sorting for the dense tables. Null/undefined values sort
 * last in either direction; numbers compare numerically, everything else via
 * localeCompare. First click on a column sorts descending.
 */
export function useSort<T>(rows: T[], initial?: { key: string; dir: SortDir }): Sort<T> {
  const [sortKey, setSortKey] = useState<string | null>(initial?.key ?? null);
  const [dir, setDir] = useState<SortDir>(initial?.dir ?? "desc");

  const toggle = (key: string) => {
    if (key === sortKey) {
      setDir((d) => (d === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(key);
      setDir("desc");
    }
  };

  const sorted = useMemo(() => {
    if (!sortKey) return rows;
    const val = (r: T) => (r as Record<string, unknown>)[sortKey];
    return [...rows].sort((a, b) => {
      const av = val(a);
      const bv = val(b);
      if (av == null && bv == null) return 0;
      if (av == null) return 1;
      if (bv == null) return -1;
      const cmp =
        typeof av === "number" && typeof bv === "number"
          ? av - bv
          : String(av).localeCompare(String(bv));
      return dir === "asc" ? cmp : -cmp;
    });
  }, [rows, sortKey, dir]);

  return { sorted, sortKey, dir, toggle };
}
