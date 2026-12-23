import { useEffect, useState } from "react";
import { Section, ErrorNote } from "../ui";
import { api, errorText } from "../../api/client";
import { useT } from "../../i18n";
import { SettingStatus, Feedback, IDLE_FEEDBACK } from "./common";

const AI_JOBS: {
  key: string;
  jobName: string;
  i18nKey: "autoTradeSetups" | "weeklyDigest";
}[] = [
  { key: "AI_JOB_AUTO_TRADE_SETUPS_ENABLED", jobName: "auto_trade_setups", i18nKey: "autoTradeSetups" },
  { key: "AI_JOB_WEEKLY_DIGEST_ENABLED", jobName: "weekly_digest", i18nKey: "weeklyDigest" },
];

/** The 2 scheduled AI generation jobs — its own card, distinct from
 * AiSettingsPanel (the provider credentials/model/limit those jobs use) and from
 * AutoExecutePanel (which places trades, not generates AI content). */
export default function ScheduledJobsPanel({ t, settings, reloadSettings }: {
  t: ReturnType<typeof useT>;
  settings: SettingStatus[] | null;
  reloadSettings: () => Promise<void>;
}) {
  const [jobBusyKey, setJobBusyKey] = useState<string | null>(null);
  const [jobRowFeedback, setJobRowFeedback] = useState<Record<string, Feedback>>({});
  const [runningTask, setRunningTask] = useState<Record<string, string>>({});

  // Asks Celery directly which jobs currently have a task active/queued,
  // so the Cancel buttons survive a page refresh (the click that started a
  // run only lives in this component's state, which a refresh wipes — the
  // server is the source of truth for what's actually still running).
  // Passive load on mount: stay quiet on failure, same as Overview's
  // daily-brief fetch — the Cancel buttons just won't reappear, Generate
  // Now still works regardless.
  useEffect(() => {
    api.get<{ running: Record<string, string> }>("/settings/system/ai-jobs/status")
      .then((resp) => {
        const byKey: Record<string, string> = {};
        for (const job of AI_JOBS) {
          const taskId = resp.running[job.jobName];
          if (taskId) byKey[job.key] = taskId;
        }
        setRunningTask(byKey);
      })
      .catch(() => undefined);
  }, []);

  const isOn = (key: string) => settings?.find((s) => s.key === key)?.value?.toLowerCase() === "true";
  // Same `configured` field AiSettingsPanel's key rows render — no second
  // fetch needed; looks up the *active* provider's key. Only gates Generate
  // Now (an immediate, real AI call that would just fail without a key) — the on/off toggle
  // stays clickable regardless, so an admin can set up a job's schedule
  // preference before ever configuring the key; the Status column already
  // shows "Blocked" instead of "Enabled" when that's the case.
  const activeProvider = (settings?.find((s) => s.key === "AI_PROVIDER")?.value ?? "anthropic").toLowerCase();
  const activeProviderKey = activeProvider === "openai" ? "OPENAI_API_KEY" : "ANTHROPIC_API_KEY";
  const aiConfigured = settings?.find((s) => s.key === activeProviderKey)?.configured ?? false;

  const toggle = async (key: string) => {
    setJobBusyKey(key);
    setJobRowFeedback((f) => ({ ...f, [key]: IDLE_FEEDBACK }));
    try {
      await api.put(`/settings/system/${key}`, { value: String(!isOn(key)) });
      await reloadSettings();
    } catch (err) {
      setJobRowFeedback((f) => ({ ...f, [key]: { status: "error", message: errorText(err) } }));
    } finally {
      setJobBusyKey(null);
    }
  };

  const generateNow = async (jobName: string, key: string) => {
    const runKey = `${key}-run`;
    setJobBusyKey(runKey);
    setJobRowFeedback((f) => ({ ...f, [key]: IDLE_FEEDBACK }));
    try {
      const resp = await api.post<{ task_id: string }>(`/settings/system/ai-jobs/${jobName}/run`);
      setRunningTask((r) => ({ ...r, [key]: resp.task_id }));
      setJobRowFeedback((f) => ({ ...f, [key]: { status: "success", message: t.settingsPage.aiJobs.queued } }));
    } catch (err) {
      setJobRowFeedback((f) => ({ ...f, [key]: { status: "error", message: errorText(err) } }));
    } finally {
      setJobBusyKey(null);
    }
  };

  const cancel = async (key: string) => {
    const taskId = runningTask[key];
    if (!taskId) return;
    const cancelKey = `${key}-cancel`;
    setJobBusyKey(cancelKey);
    setJobRowFeedback((f) => ({ ...f, [key]: IDLE_FEEDBACK }));
    try {
      await api.del(`/settings/system/ai-jobs/tasks/${taskId}`);
      setRunningTask((r) => {
        const next = { ...r };
        delete next[key];
        return next;
      });
      setJobRowFeedback((f) => ({ ...f, [key]: { status: "success", message: t.settingsPage.aiJobs.cancelled } }));
    } catch (err) {
      setJobRowFeedback((f) => ({ ...f, [key]: { status: "error", message: errorText(err) } }));
    } finally {
      setJobBusyKey(null);
    }
  };

  return (
    <Section title={t.settingsPage.aiJobs.title} className="!h-auto">
      <p className="mb-2 text-[11px] text-zinc-500">{t.settingsPage.aiJobs.hint}</p>
      {!aiConfigured && (
        <p className="mb-2 text-[11px] text-zinc-500">{t.settingsPage.aiJobs.aiKeyMissingHint}</p>
      )}
      <div className="sm:grid sm:grid-cols-[1fr_auto_auto] sm:items-center sm:gap-x-4 sm:gap-y-2">
        {settings === null ? null : (
        <>
        <div className="hidden sm:block" />
        <div className="hidden text-center text-[10px] uppercase tracking-wide text-zinc-500 sm:block">
          {t.settingsPage.aiJobs.enabledHeader}
        </div>
        <div className="hidden text-center text-[10px] uppercase tracking-wide text-zinc-500 sm:block">
          {t.settingsPage.aiJobs.actionHeader}
        </div>
        {AI_JOBS.map((job, idx) => {
          const on = isOn(job.key);
          const feedback = jobRowFeedback[job.key] ?? IDLE_FEEDBACK;
          const meta = t.settingsPage.aiJobs[job.i18nKey];
          return (
            <div key={job.key} className="border-b border-zinc-800 py-3 last:border-0 sm:contents sm:border-0 sm:py-0">
              {idx > 0 && (
                <div className="hidden border-t border-zinc-800 sm:col-span-3 sm:mt-2 sm:block" />
              )}
              <div className="text-xs text-zinc-300">
                {meta.label}
                <div className="text-[11px] text-zinc-500">{meta.cadence}</div>
              </div>
              <div className={`mt-1 text-[11px] sm:mt-0 sm:text-center ${
                !aiConfigured ? "text-amber-400" : on ? "text-emerald-400" : "text-zinc-400"
              }`}>
                {/* The stored on/off preference is unchanged either way — this
                    only reflects that it can't actually run without a key,
                    without overriding what the admin asked for. */}
                {!aiConfigured
                  ? (on ? t.settingsPage.aiJobs.blockedStatusOn : t.settingsPage.aiJobs.blockedStatusOff)
                  : on ? t.settingsPage.autoExecute.enabled : t.settingsPage.autoExecute.disabled}
              </div>
              <div className="mt-2 flex flex-wrap gap-2 sm:mt-0 sm:justify-self-start">
                <button type="button" disabled={jobBusyKey === job.key}
                        onClick={() => toggle(job.key)}
                        className={`${on ? "btn" : "btn-primary"} sm:min-w-[6.5rem]`}>
                  {on ? t.settingsPage.aiJobs.disableAction : t.settingsPage.aiJobs.enableAction}
                </button>
                {runningTask[job.key] ? (
                  <button type="button" disabled={jobBusyKey === `${job.key}-cancel`}
                          onClick={() => cancel(job.key)} className="btn-danger sm:min-w-[9rem]">
                    {jobBusyKey === `${job.key}-cancel` ? t.settingsPage.aiJobs.cancelling : t.settingsPage.aiJobs.cancel}
                  </button>
                ) : (
                  <button type="button" disabled={jobBusyKey === `${job.key}-run` || !aiConfigured}
                          onClick={() => generateNow(job.jobName, job.key)} className="btn sm:min-w-[9rem]">
                    {jobBusyKey === `${job.key}-run` ? t.settingsPage.aiJobs.generating : t.settingsPage.aiJobs.generateNow}
                  </button>
                )}
              </div>
              {job.jobName === "auto_trade_setups" && (
                <div className="mt-1 text-[11px] text-zinc-500 sm:col-span-3">
                  {t.settingsPage.aiJobs.autoTradeSetupsWarning}
                </div>
              )}
              {feedback.status === "error" && (
                <div className="mt-1 sm:col-span-3"><ErrorNote text={feedback.message ?? ""} /></div>
              )}
              {feedback.status === "success" && (
                <div role="status" className="mt-1 text-[11px] text-emerald-400 sm:col-span-3">{feedback.message}</div>
              )}
            </div>
          );
        })}
        </>
        )}
      </div>
    </Section>
  );
}
