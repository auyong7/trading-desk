import { FormEvent, ReactNode, useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { GripVertical, List, Plus, Trash2 } from "lucide-react";
import {
  DndContext, DragEndEvent, KeyboardSensor, PointerSensor, closestCenter, useSensor, useSensors,
} from "@dnd-kit/core";
import {
  SortableContext, arrayMove, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { api } from "../api/client";
import { ScreenerResponse, WatchAlert } from "../api/types";
import { useQuotes } from "../hooks/useQuotes";
import ModuleGuide from "../components/ModuleGuide";
import { Empty, ErrorNote, ScoreBadge, Section, Spinner, fmt } from "../components/ui";
import { SortHeader } from "../components/SortHeader";
import { useSort } from "../hooks/useSort";
import { isValidTicker, symbolExists } from "../lib/ticker";
import { AsOfFooter, formatMarketDateTime, oldestIso } from "../lib/asOf";
import { useWatchlists } from "../stores/watchlist";
import { useT } from "../i18n";

const ALERT_KIND_KEYS = ["price_above", "price_below", "score_above", "score_below"] as const;

/** A <tr> that can be dragged by its handle (see the grip button rendered via
 * `children`) rather than by clicking anywhere in the row — the row also
 * holds a Link and a remove button that need normal clicks to keep working. */
function SortableRow({ id, disabled, children }: {
  id: string; disabled: boolean; children: (handleProps: Record<string, unknown>) => ReactNode;
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } =
    useSortable({ id, disabled });
  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
    opacity: isDragging ? 0.5 : undefined,
  };
  return <tr ref={setNodeRef} style={style}>{children({ ...attributes, ...listeners })}</tr>;
}

export default function Watchlist() {
  const t = useT();
  const ALERT_KINDS = ALERT_KIND_KEYS.map((k) => [k, t.watchlistPage.alertKindLabels[k]] as const);
  // "Default" is the backend/store key for the auto-seeded list (see
  // stores/watchlist.ts) — never renamed, only its displayed label; a
  // user-created list name is free-form input and stays as typed.
  const displayName = (name: string) => name === "Default" ? t.watchlistPage.defaultListName : name;
  const {
    lists, active, loaded: watchlistsLoaded, setActive, createList, deleteList, addSymbol, removeSymbol,
    reorderSymbols,
  } = useWatchlists();
  const symbols = lists[active] ?? [];
  const symbolsKey = symbols.slice().sort().join(",");
  const quotes = useQuotes(symbols);
  const [scores, setScores] = useState<Record<string, number>>({});
  const [scoresAsOf, setScoresAsOf] = useState<string | null>(null);
  const [newSymbol, setNewSymbol] = useState("");
  const [symbolChecking, setSymbolChecking] = useState(false);
  const [symbolError, setSymbolError] = useState<string | null>(null);
  const [newList, setNewList] = useState("");
  const [alerts, setAlerts] = useState<WatchAlert[] | null>(null);
  const [alertSymbol, setAlertSymbol] = useState("");
  const [alertKind, setAlertKind] = useState<string>("price_above");
  const [alertThreshold, setAlertThreshold] = useState("");
  const [alertError, setAlertError] = useState<string | null>(null);

  const loadAlerts = useCallback(() => {
    api.get<{ alerts: WatchAlert[] }>("/data/alerts")
      .then((r) => setAlerts(r.alerts))
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    // one screener call returns every cached score; map what we watch.
    // Passing our own symbols lets the backend compute-and-cache any of
    // them on demand if the nightly score refresh hasn't reached them yet.
    const symbolsParam = symbolsKey ? `&symbols=${encodeURIComponent(symbolsKey)}` : "";
    const load = () => api.get<ScreenerResponse>(`/data/screener?limit=500${symbolsParam}`)
      .then((r) => {
        setScores(Object.fromEntries(r.results.map((x) => [x.symbol, x.score])));
        setScoresAsOf(oldestIso(r.results.map((x) => x.computed_at)));
      })
      .catch(() => undefined);
    load();
    // Scores are recomputed server-side (nightly + on-demand), so re-poll to
    // pick them up without a page reload — but not while the tab is hidden.
    let id: ReturnType<typeof setInterval> | undefined;
    const start = () => { id ??= setInterval(load, 60_000); };
    const stop = () => { clearInterval(id); id = undefined; };
    const onVisibility = () => {
      if (document.visibilityState === "hidden") stop();
      else { load(); start(); }
    };
    if (document.visibilityState !== "hidden") start();
    document.addEventListener("visibilitychange", onVisibility);
    return () => { stop(); document.removeEventListener("visibilitychange", onVisibility); };
  }, [symbolsKey]);

  useEffect(() => {
    loadAlerts();
  }, [loadAlerts]);

  const submitAlert = async (e: FormEvent) => {
    e.preventDefault();
    const threshold = parseFloat(alertThreshold);
    if (!alertSymbol || !threshold) {
      setAlertError(t.watchlistPage.enterSymbolAndThreshold);
      return;
    }
    setAlertError(null);
    await api.post("/data/alerts", {
      symbol: alertSymbol.toUpperCase(), kind: alertKind, threshold,
    }).catch(() => undefined);
    setAlertSymbol("");
    setAlertThreshold("");
    loadAlerts();
  };

  const deleteAlert = async (id: number) => {
    await api.del(`/data/alerts/${id}`).catch(() => undefined);
    loadAlerts();
  };

  const rows = symbols.map((sym) => {
    const q = quotes[sym];
    const spread = q?.bid && q?.ask
      ? ((q.ask - q.bid) / ((q.ask + q.bid) / 2)) * 100 : null;
    return {
      sym,
      bid: q?.bid ?? null,
      ask: q?.ask ?? null,
      spread,
      score: scores[sym] ?? null,
    };
  });
  const sort = useSort(rows);
  // Dragging only reflects the persisted order when no column sort is
  // overriding it — useSort has no "clear sort" control today, so once the
  // user clicks a column header they're in that column's order until they
  // switch lists/reload.
  const manualOrder = sort.sortKey === null;
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 4 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const handleDragEnd = (event: DragEndEvent) => {
    const { active: activeRow, over } = event;
    if (!over || activeRow.id === over.id) return;
    const oldIndex = symbols.indexOf(activeRow.id as string);
    const newIndex = symbols.indexOf(over.id as string);
    if (oldIndex === -1 || newIndex === -1) return;
    reorderSymbols(arrayMove(symbols, oldIndex, newIndex));
  };

  const submitSymbol = async (e: FormEvent) => {
    e.preventDefault();
    const sym = newSymbol.trim().toUpperCase();
    setSymbolError(null);
    if (!isValidTicker(sym)) {
      setSymbolError(t.watchlistPage.invalidTickerFormat(newSymbol));
      return;
    }
    setSymbolChecking(true);
    const found = await symbolExists(sym);
    setSymbolChecking(false);
    if (!found) {
      setSymbolError(t.watchlistPage.tickerNotFound(sym));
      return;
    }
    addSymbol(sym);
    setNewSymbol("");
  };
  const submitList = (e: FormEvent) => {
    e.preventDefault();
    createList(newList);
    setNewList("");
  };

  return (
    <div className="space-y-4 lg:w-4/5">
      <div className="flex flex-wrap items-center gap-2">
        {Object.keys(lists).map((name) => (
          <button key={name} onClick={() => setActive(name)}
            className={name === active ? "btn bg-emerald-800 hover:bg-emerald-700 text-white" : "btn-secondary"}>
            <List size={14} aria-hidden="true" />
            {displayName(name)} <span className="text-zinc-500">({lists[name].length})</span>
          </button>
        ))}
        <form onSubmit={submitList} className="flex gap-1">
          <input className="input w-32" placeholder={t.watchlistPage.newListPlaceholder}
                 value={newList} onChange={(e) => setNewList(e.target.value)} />
        </form>
        {Object.keys(lists).length > 1 && (
          <button className="btn-danger" onClick={() => deleteList(active)}>
            <Trash2 size={14} aria-hidden="true" />{t.watchlistPage.deleteListLabel(displayName(active))}
          </button>
        )}
      </div>

      <Section title={t.watchlistPage.watchlistTitle(displayName(active))}
        right={
          <form onSubmit={submitSymbol}>
            <input className="input w-32" placeholder={t.watchlistPage.addSymbolPlaceholder} disabled={symbolChecking}
                   value={newSymbol} onChange={(e) => setNewSymbol(e.target.value)}
                   onBlur={() => setSymbolError(null)} />
          </form>
        }>
        {symbolError && <ErrorNote text={symbolError} />}
        <div className="mt-2">
          {!watchlistsLoaded ? (
            <Spinner />
          ) : symbols.length === 0 ? (
            <Empty text={t.watchlistPage.noSymbols} />
          ) : (
            <>
              <div className="hidden overflow-x-auto md:block">
                {/* DndContext wraps the whole <table> (not just <tbody>) so its own
                    internal accessibility live-region <div> isn't rendered as a direct
                    child of <table> — that's invalid HTML and jsdom/React warn about it. */}
                <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={handleDragEnd}>
                  <table className="ttable">
                    <thead>
                      <tr>
                        <th scope="col" className="w-4"></th>
                        <SortHeader label={t.watchlistPage.colSymbol} k="sym" sort={sort} />
                        <SortHeader label={t.watchlistPage.colBid} k="bid" sort={sort} className="num" />
                        <SortHeader label={t.watchlistPage.colAsk} k="ask" sort={sort} className="num" />
                        <SortHeader label={t.watchlistPage.colSpread} k="spread" sort={sort} className="num" />
                        <SortHeader label={t.watchlistPage.colScore} k="score" sort={sort} className="num" />
                        <th scope="col"></th>
                      </tr>
                    </thead>
                    <SortableContext items={symbols} strategy={verticalListSortingStrategy}>
                      <tbody>
                        {sort.sorted.map((r) => (
                          <SortableRow key={r.sym} id={r.sym} disabled={!manualOrder}>
                            {(handleProps) => (
                              <>
                                <td>
                                  {manualOrder && (
                                    <button type="button" className="cursor-grab text-zinc-600 hover:text-zinc-300"
                                            aria-label={t.watchlistPage.reorderAria(r.sym)} {...handleProps}>
                                      <GripVertical size={14} aria-hidden="true" />
                                    </button>
                                  )}
                                </td>
                                <td>
                                  <Link className="font-medium text-emerald-400 hover:underline"
                                        to={`/stocks/${r.sym}`}>{r.sym}</Link>
                                </td>
                                <td className="num">{fmt(r.bid)}</td>
                                <td className="num">{fmt(r.ask)}</td>
                                <td className="num">{r.spread === null ? "—" : r.spread.toFixed(3)}</td>
                                <td className="num"><ScoreBadge score={r.score} /></td>
                                <td className="text-right">
                                  <button className="text-zinc-600 hover:text-red-400"
                                          aria-label={t.watchlistPage.removeAria(r.sym)}
                                          onClick={() => removeSymbol(r.sym)}>✕</button>
                                </td>
                              </>
                            )}
                          </SortableRow>
                        ))}
                      </tbody>
                    </SortableContext>
                  </table>
                </DndContext>
              </div>

              {/* No table below md — a fixed 7-column table can only fit a phone
                  screen by scrolling sideways. Each symbol instead wraps across
                  up to two lines: identity + remove on line one, quote details
                  on line two (or more, if even that doesn't fit). Column
                  sorting and drag-to-reorder stay desktop-only (see above). */}
              <div className="divide-y divide-zinc-800 border-t border-zinc-800 md:hidden" data-testid="mobile-watchlist">
                {sort.sorted.map((r) => (
                  <div key={r.sym} data-testid="mobile-watchlist-row"
                       className="flex flex-wrap items-center gap-x-2 gap-y-1 py-2">
                    <Link className="block w-16 shrink-0 truncate font-medium text-emerald-400 hover:underline"
                          to={`/stocks/${r.sym}`}>{r.sym}</Link>
                    <div data-testid="mobile-score-slot" className="flex w-14 shrink-0 justify-center">
                      <ScoreBadge score={r.score} />
                    </div>
                    <button className="ml-auto text-zinc-600 hover:text-red-400"
                            aria-label={t.watchlistPage.removeAria(r.sym)}
                            onClick={() => removeSymbol(r.sym)}>✕</button>
                    <div className="flex basis-full flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-zinc-500">
                      <span>{t.watchlistPage.colBid} {fmt(r.bid)}</span>
                      <span>{t.watchlistPage.colAsk} {fmt(r.ask)}</span>
                      <span>{t.watchlistPage.colSpread} {r.spread === null ? "—" : r.spread.toFixed(3)}</span>
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
        <div className="mt-2 text-[10px] text-zinc-600">
          {t.watchlistPage.liveBidAskNote}
        </div>
        <AsOfFooter iso={scoresAsOf} title={t.watchlistPage.scoreFooterTitle} />
      </Section>

      <Section title={t.watchlistPage.alertsTitle}
        right={
          <form onSubmit={submitAlert} className="flex flex-wrap items-center gap-1">
            <input className="input w-20 sm:w-24" placeholder={t.watchlistPage.symbolPlaceholder}
                   value={alertSymbol} onChange={(e) => setAlertSymbol(e.target.value)} />
            <select className="input w-24 sm:w-28" value={alertKind}
                    onChange={(e) => setAlertKind(e.target.value)}>
              {ALERT_KINDS.map(([k, label]) => (
                <option key={k} value={k}>{label}</option>
              ))}
            </select>
            <input className="input w-20 sm:w-24" placeholder={t.watchlistPage.thresholdPlaceholder} type="number" step="any"
                   value={alertThreshold} onChange={(e) => setAlertThreshold(e.target.value)} />
            <button className="btn-secondary" type="submit">
              <Plus size={14} aria-hidden="true" />{t.watchlistPage.addAlert}
            </button>
          </form>
        }>
        {alertError && <ErrorNote text={alertError} />}
        {alerts === null ? (
          <Spinner />
        ) : alerts.length === 0 ? (
          <Empty text={t.watchlistPage.noAlerts} />
        ) : (
          <div className="overflow-x-auto">
            <table className="ttable">
              <thead>
                <tr><th>{t.watchlistPage.colSymbol}</th><th>{t.watchlistPage.colCondition}</th>
                    <th className="num">{t.watchlistPage.colStatus}</th><th></th></tr>
              </thead>
              <tbody>
                {alerts.map((a) => (
                  <tr key={a.id} className={a.active ? "" : "opacity-60"}>
                    <td>
                      <Link className="font-medium text-emerald-400 hover:underline"
                            to={`/stocks/${a.symbol}`}>{a.symbol}</Link>
                    </td>
                    <td>
                      {ALERT_KINDS.find(([k]) => k === a.kind)?.[1] ?? a.kind}{" "}
                      {a.threshold}
                    </td>
                    <td className="text-right">
                      {a.active ? (
                        <span className="text-emerald-400">{t.watchlistPage.armed}</span>
                      ) : (
                        <span className="text-caution">
                          {t.watchlistPage.triggeredPrefix} {a.triggered_value ?? "?"}
                          {a.triggered_at ? ` — ${formatMarketDateTime(a.triggered_at)} ET` : ""}
                        </span>
                      )}
                    </td>
                    <td className="text-right">
                      <button className="text-zinc-600 hover:text-red-400"
                              onClick={() => deleteAlert(a.id)}>✕</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>

      <ModuleGuide id="watchlist" />
    </div>
  );
}
