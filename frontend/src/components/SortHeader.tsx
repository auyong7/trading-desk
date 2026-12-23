import { Sort } from "../hooks/useSort";
import { Glossy } from "./Glossy";

/** Sortable <th> for .ttable columns — click to sort, click again to flip. */
export function SortHeader<T>({ label, k, sort, className }: {
  label: string;
  k: string;
  sort: Sort<T>;
  className?: string;
}) {
  const active = sort.sortKey === k;
  return (
    <th scope="col" className={className}
        aria-sort={active ? (sort.dir === "asc" ? "ascending" : "descending") : undefined}>
      <button
        type="button"
        onClick={() => sort.toggle(k)}
        className="focus-ring inline-flex items-center gap-0.5 uppercase tracking-wider transition-colors hover:text-zinc-300"
      >
        <Glossy>{label}</Glossy>
        <span aria-hidden="true"
              className={`text-[9px] ${active ? "text-emerald-400" : "text-zinc-600"}`}>
          {active && sort.dir === "asc" ? "▲" : "▼"}
        </span>
      </button>
    </th>
  );
}
