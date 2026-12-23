import { ReactNode, useCallback, useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { api, ApiError } from "../api/client";
import { ErrorNote, Section, Spinner } from "../components/ui";
import { useT } from "../i18n";
import { formatAsOf } from "../lib/asOf";

const REFRESH_MS = 15_000;

type Failed = { error: string };
interface Worker { name: string; queues: string[]; active_tasks: number }
interface Snapshot {
  api: { status: string; db: string; redis: string };
  celery: { online: number; workers: Worker[] } | Failed;
  queues: { depth: Record<string, number> } | Failed;
  tasks: {
    sampled: number; success: number; failure: number; last_finished: string | null;
    last_failure: { exc_type: string; exc_message: string; date_done: string | null } | null;
  } | Failed;
  host: { mem_total_mb: number; mem_available_mb: number; swap_total_mb: number; swap_used_mb: number;
          load_1m: number; load_5m: number; load_15m: number } | Failed;
  data: { symbols_latest_bar: number; last_ingestion: string | null; feed_status: string;
          missing_candle_alerts: unknown[] } | Failed;
  alerts: { configured: string[]; verified: string[];
            last_test: { at: string; channels: Record<string, string> } | null } | Failed;
  timestamp: string;
}

function isFailed(s: object): s is Failed {
  return "error" in s;
}

function Dot({ ok }: { ok: boolean }) {
  return <span aria-hidden="true" className={`inline-block h-2 w-2 rounded-full ${ok ? "bg-bull" : "bg-bear"}`} />;
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-3 border-b border-zinc-800/60 py-1.5 text-xs last:border-0">
      <span className="text-zinc-500">{label}</span>
      <span className="text-right tabular-nums text-zinc-200">{children}</span>
    </div>
  );
}

function ago(iso: string | null, now: number): string | null {
  if (!iso) return null;
  const mins = Math.max(0, Math.round((now - new Date(iso).getTime()) / 60_000));
  if (mins < 1) return "<1 min ago";
  if (mins < 120) return `${mins} min ago`;
  return `${Math.round(mins / 60)} h ago`;
}

export default function SystemStatus() {
  const t = useT().systemStatus;
  const [snap, setSnap] = useState<Snapshot | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [testing, setTesting] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setSnap(await api.get<Snapshot>("/health/system"));
      setErr(null);
    } catch (e) {
      setErr(e instanceof ApiError && e.status === 403 ? t.adminOnly : t.loadFailed);
    } finally {
      setLoading(false);
    }
  }, [t.adminOnly, t.loadFailed]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- initial fetch on mount; load() sets state only after awaiting the request
    void load();
    const id = setInterval(() => void load(), REFRESH_MS);
    return () => clearInterval(id);
  }, [load]);

  async function sendTestAlert() {
    setTesting(true);
    try {
      await api.post("/health/alerts/test");
      await load();
    } catch {
      setErr(t.alerts.testFailed);
    } finally {
      setTesting(false);
    }
  }

  // "ago" is measured against the server's snapshot time, not the browser clock.
  const now = snap ? new Date(snap.timestamp).getTime() : 0;
  const apiOk = snap?.api.status === "ok";
  const alerts = snap?.alerts ?? { configured: [], verified: [], last_test: null };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-3">
        <h1 className="text-lg font-semibold text-zinc-100">{t.title}</h1>
        <div className="flex items-center gap-3 text-xs text-zinc-500">
          {snap && <span>{t.updated} {formatAsOf(snap.timestamp)}</span>}
          <button type="button" onClick={() => void load()} disabled={loading}
                  className="focus-ring flex items-center gap-1 rounded border border-zinc-700 px-2 py-1 text-zinc-300 hover:bg-zinc-800 disabled:opacity-50">
            <RefreshCw size={12} aria-hidden="true" className={loading ? "animate-spin" : undefined} />
            {t.refresh}
          </button>
        </div>
      </div>

      {err && <ErrorNote text={err} />}
      {!snap && !err && <Spinner />}

      {snap && (
        <div className="grid gap-4 md:grid-cols-2">
          <Section title={t.api.title}>
            <Row label={t.api.overall}><Dot ok={apiOk} /> {snap.api.status}</Row>
            <Row label={t.api.db}><Dot ok={snap.api.db === "ok"} /> {snap.api.db}</Row>
            <Row label={t.api.redis}><Dot ok={snap.api.redis === "ok"} /> {snap.api.redis}</Row>
          </Section>

          <Section title={t.celery.title}>
            {isFailed(snap.celery) ? <ErrorNote text={snap.celery.error} /> : (
              <>
                <Row label={t.celery.online}><Dot ok={snap.celery.online > 0} /> {snap.celery.online}</Row>
                {snap.celery.workers.map((w) => (
                  <div key={w.name} className="border-b border-zinc-800/60 py-1.5 text-xs last:border-0">
                    <div className="text-zinc-200">{w.name}</div>
                    <div className="text-zinc-500">
                      {t.celery.activeTasks}: {w.active_tasks} · {t.celery.queues}: {w.queues.join(", ") || "—"}
                    </div>
                  </div>
                ))}
              </>
            )}
          </Section>

          <Section title={t.queues.title}>
            {isFailed(snap.queues) ? <ErrorNote text={snap.queues.error} /> :
              Object.entries(snap.queues.depth).map(([q, n]) => <Row key={q} label={q}>{n}</Row>)}
          </Section>

          <Section title={t.tasks.title}>
            {isFailed(snap.tasks) ? <ErrorNote text={snap.tasks.error} /> : (
              <>
                <Row label={t.tasks.lastFinished}>
                  {ago(snap.tasks.last_finished, now) ?? t.tasks.none}
                </Row>
                <Row label={t.tasks.success}>{snap.tasks.success}</Row>
                <Row label={t.tasks.failure}>{snap.tasks.failure}</Row>
                {snap.tasks.last_failure && (
                  <div className="pt-2 text-[11px] text-zinc-500">
                    {t.tasks.lastFailure}: <span className="text-bear">{snap.tasks.last_failure.exc_type}</span>{" "}
                    {snap.tasks.last_failure.exc_message}
                  </div>
                )}
                <div className="pt-2 text-[10px] text-zinc-600">{t.tasks.note.replace("{n}", String(snap.tasks.sampled))}</div>
              </>
            )}
          </Section>

          <Section title={t.host.title}>
            {isFailed(snap.host) ? <ErrorNote text={snap.host.error} /> : (
              <>
                <Row label={t.host.memory}>
                  {snap.host.mem_total_mb - snap.host.mem_available_mb} / {snap.host.mem_total_mb} MB
                </Row>
                <Row label={t.host.available}>{snap.host.mem_available_mb} MB</Row>
                <Row label={t.host.swap}>{snap.host.swap_used_mb} / {snap.host.swap_total_mb} MB</Row>
                <Row label={t.host.load}>
                  {snap.host.load_1m.toFixed(2)} · {snap.host.load_5m.toFixed(2)} · {snap.host.load_15m.toFixed(2)}
                </Row>
              </>
            )}
          </Section>

          <Section title={t.data.title}>
            {isFailed(snap.data) ? <ErrorNote text={snap.data.error} /> : (
              <>
                <Row label={t.data.symbols}>{snap.data.symbols_latest_bar}</Row>
                <Row label={t.data.lastIngestion}>
                  {formatAsOf(snap.data.last_ingestion) ?? t.tasks.none}
                </Row>
                <Row label={t.data.feed}><Dot ok={snap.data.feed_status === "live"} /> {snap.data.feed_status}</Row>
                <Row label={t.data.gaps}>{snap.data.missing_candle_alerts.length}</Row>
              </>
            )}
          </Section>

          <Section title={t.alerts.title}>
            {isFailed(alerts) ? <ErrorNote text={alerts.error} /> :
              alerts.configured.length === 0 ? <ErrorNote text={t.alerts.none} /> : (
              <>
                {alerts.configured.map((channel) => (
                  <Row key={channel} label={channel}>
                    <Dot ok={alerts.verified.includes(channel)} />{" "}
                    <span>{alerts.last_test?.channels[channel] ?? t.alerts.untested}</span>
                  </Row>
                ))}
                <Row label={t.alerts.lastTest}>{formatAsOf(alerts.last_test?.at ?? null) ?? t.tasks.none}</Row>
                <button type="button" onClick={() => void sendTestAlert()} disabled={testing}
                        className="focus-ring mt-2 rounded border border-zinc-700 px-2 py-1 text-xs text-zinc-300 hover:bg-zinc-800 disabled:opacity-50">
                  {t.alerts.send}
                </button>
                <div className="pt-2 text-[10px] text-zinc-600">{t.alerts.note}</div>
              </>
            )}
          </Section>
        </div>
      )}
    </div>
  );
}
