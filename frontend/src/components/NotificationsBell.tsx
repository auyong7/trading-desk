import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Bell, X } from "lucide-react";
import { api } from "../api/client";
import { WatchAlert } from "../api/types";
import { useUi } from "../stores/ui";
import { useT } from "../i18n";

const KIND_LABELS: Record<string, string> = {
  price_above: "Price ≥",
  price_below: "Price ≤",
  score_above: "Score ≥",
  score_below: "Score ≤",
};

function relTime(iso: string): string {
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60_000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.round(mins / 60);
  if (hours < 48) return `${hours}h ago`;
  return `${Math.round(hours / 24)}d ago`;
}

/**
 * Poll-based notifications inbox over /data/alerts (evaluated server-side every
 * 5 minutes during market hours; one-shot). There is no push channel — this
 * refreshes every 60s and tracks "unread" client-side via the persisted
 * alertsSeenAt timestamp.
 */
export default function NotificationsBell() {
  const [alerts, setAlerts] = useState<WatchAlert[]>([]);
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);
  const { alertsSeenAt, markAlertsSeen } = useUi();
  const t = useT();

  const load = useCallback(() => {
    api.get<{ alerts: WatchAlert[] }>("/data/alerts")
      .then((r) => setAlerts(r.alerts))
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    load();
    const id = setInterval(load, 60_000);
    return () => clearInterval(id);
  }, [load]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    const onClick = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onClick);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onClick);
    };
  }, [open]);

  const triggered = alerts
    .filter((a) => a.triggered_at !== null)
    .sort((a, b) => (a.triggered_at! > b.triggered_at! ? -1 : 1))
    .slice(0, 20);
  const unread = triggered.filter(
    (a) => !alertsSeenAt || a.triggered_at! > alertsSeenAt,
  ).length;

  const deleteAlert = async (id: number) => {
    await api.del(`/data/alerts/${id}`).catch(() => undefined);
    load();
  };

  return (
    <div ref={wrapRef} className="relative">
      <button
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-controls="notifications-popup"
        aria-label={unread > 0 ? t.notifications.unread(unread) : t.notifications.label}
        title={unread > 0 ? t.notifications.unread(unread) : t.notifications.label}
        className="focus-ring relative flex h-8 w-8 items-center justify-center rounded border border-transparent text-zinc-400 transition-colors hover:border-zinc-700 hover:bg-zinc-800/40 hover:text-zinc-200"
      >
        <Bell size={15} aria-hidden="true" />
        {unread > 0 && (
          <span aria-hidden="true"
                className="absolute -right-0.5 -top-0.5 flex h-3.5 min-w-3.5 items-center justify-center rounded-full bg-bear px-0.5 text-[8px] font-bold text-white">
            {unread > 9 ? "9+" : unread}
          </span>
        )}
      </button>

      {open && (
        <div id="notifications-popup" role="region"
             className="fixed right-4 top-12 z-50 w-80 max-w-[calc(100vw-2rem)] rounded border border-zinc-800 bg-zinc-950 shadow-lg"
             aria-label={t.notifications.title}>
          <div className="flex items-center justify-between border-b border-zinc-800 px-3 py-2">
            <span className="text-[10px] font-semibold uppercase tracking-widest text-zinc-500">
              {t.notifications.title}
            </span>
            {triggered.length > 0 && (
              <button className="focus-ring text-[10px] text-emerald-400 hover:underline"
                      onClick={markAlertsSeen}>
                {t.notifications.markAllRead}
              </button>
            )}
          </div>
          <div className="max-h-80 overflow-y-auto">
            {triggered.length === 0 ? (
              <div className="p-3 text-xs text-zinc-600">
                {t.notifications.empty}
              </div>
            ) : (
              triggered.map((a) => {
                const isUnread = !alertsSeenAt || a.triggered_at! > alertsSeenAt;
                return (
                  <div key={a.id}
                       className={`flex items-start gap-2 border-b border-zinc-800 px-3 py-2 text-xs transition-colors hover:bg-zinc-900/40 ${
                         isUnread ? "" : "opacity-60"
                       }`}>
                    <div className="min-w-0 flex-1">
                      <Link to={`/stocks/${a.symbol}`}
                            className="focus-ring font-medium text-emerald-400 hover:underline"
                            onClick={() => setOpen(false)}>
                        {a.symbol}
                      </Link>
                      <div className="text-zinc-400">
                        {KIND_LABELS[a.kind] ?? a.kind} {a.threshold} — triggered at{" "}
                        <span className="tabular-nums">{a.triggered_value ?? "?"}</span>
                      </div>
                      <div className="text-[10px] text-zinc-600">{relTime(a.triggered_at!)}</div>
                    </div>
                    <button aria-label={t.notifications.deleteAlert(a.symbol)}
                            className="focus-ring mt-0.5 rounded text-zinc-600 transition-colors hover:text-red-400"
                            onClick={() => deleteAlert(a.id)}>
                      <X size={12} aria-hidden="true" />
                    </button>
                  </div>
                );
              })
            )}
          </div>
          <div className="border-t border-zinc-800 px-3 py-2">
            <Link to="/watchlist" className="focus-ring text-[11px] text-zinc-400 hover:text-zinc-200"
                  onClick={() => setOpen(false)}>
              {t.notifications.manageAlerts}
            </Link>
          </div>
        </div>
      )}
    </div>
  );
}
