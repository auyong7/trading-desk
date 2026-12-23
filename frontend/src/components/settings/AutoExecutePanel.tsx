import { useEffect, useState } from "react";
import { Section, ErrorNote } from "../ui";
import { api, errorText } from "../../api/client";
import { useT } from "../../i18n";
import { SettingStatus, Feedback, IDLE_FEEDBACK } from "./common";

interface AutoExecuteStatus {
  enabled: boolean;
  paper_mode: boolean;
  ai_configured: boolean;
}

/** "Auto-execute" (places trades from AI-generated setups) gets its own
 * clearly-labeled card, distinct from AiSettingsPanel's "Trade Setup
 * Generation" job (which only produces the candidate setups this consumes)
 * — the two were previously both inside the generic "System Settings" card
 * under near-identical names, which is what made them easy to confuse. */
export default function AutoExecutePanel({ t, settings, reloadSettings }: {
  t: ReturnType<typeof useT>;
  settings: SettingStatus[] | null;
  reloadSettings: () => Promise<void>;
}) {
  const [autoExecute, setAutoExecute] = useState<AutoExecuteStatus | null>(null);
  const [autoExecuteBusy, setAutoExecuteBusy] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [rowFeedback, setRowFeedback] = useState<Record<string, Feedback>>({});

  const loadAutoExecute = async () => {
    try {
      setAutoExecute(await api.get<AutoExecuteStatus>("/execution/auto-execute"));
    } catch (err) {
      setLoadError(errorText(err));
    }
  };
  useEffect(() => { loadAutoExecute(); }, []);

  const toggleAutoExecute = async () => {
    if (!autoExecute) return;
    setAutoExecuteBusy(true);
    setLoadError(null);
    try {
      const result = await api.post<{ enabled: boolean }>("/execution/auto-execute", {
        enabled: !autoExecute.enabled,
      });
      setAutoExecute({ ...autoExecute, enabled: result.enabled });
    } catch (err) {
      setLoadError(errorText(err));
    } finally {
      setAutoExecuteBusy(false);
    }
  };

  // AUTO_EXECUTE_AI_SETUPS has two independent controls: the live Redis
  // override above (toggleAutoExecute) and this DB row, which is only the
  // fallback default used when no live override has ever been set.
  const AUTO_EXECUTE_KEY = "AUTO_EXECUTE_AI_SETUPS";
  const autoExecuteDefaultRow = settings?.find((s) => s.key === AUTO_EXECUTE_KEY);
  const autoExecuteDefaultOn = autoExecuteDefaultRow?.value?.toLowerCase() === "true";

  const toggleAutoExecuteDefault = async () => {
    setBusyKey(AUTO_EXECUTE_KEY);
    setRowFeedback((f) => ({ ...f, [AUTO_EXECUTE_KEY]: IDLE_FEEDBACK }));
    try {
      await api.put(`/settings/system/${AUTO_EXECUTE_KEY}`, { value: String(!autoExecuteDefaultOn) });
      await reloadSettings();
      setRowFeedback((f) => ({ ...f, [AUTO_EXECUTE_KEY]: { status: "success", message: t.settingsPage.systemSettings.saved } }));
    } catch (err) {
      setRowFeedback((f) => ({ ...f, [AUTO_EXECUTE_KEY]: { status: "error", message: errorText(err) } }));
    } finally {
      setBusyKey(null);
    }
  };

  // Guard: turning auto-execute ON is only allowed once its two safety
  // prerequisites are both true — paper mode (no real money) and a
  // configured AI key (setups can actually be generated). Turning it OFF
  // is always allowed regardless, since that's the safe direction and must
  // never be blocked by a UI guard.
  const canEnableAutoExecute = !!autoExecute && autoExecute.paper_mode && autoExecute.ai_configured;

  return (
    <Section title={t.settingsPage.autoExecute.title} className="!h-auto">
      <p className="mb-2 text-[11px] text-zinc-500">{t.settingsPage.autoExecute.hint}</p>
      {loadError && <ErrorNote text={loadError} />}
      {(autoExecute || autoExecuteDefaultRow) && (
        <div className="sm:grid sm:grid-cols-[1fr_auto_auto] sm:items-center sm:gap-x-4 sm:gap-y-2">
          <div className="hidden sm:block" />
          <div className="hidden text-center text-[10px] uppercase tracking-wide text-zinc-500 sm:block">
            {t.settingsPage.autoExecute.statusHeader}
          </div>
          <div className="hidden text-center text-[10px] uppercase tracking-wide text-zinc-500 sm:block">
            {t.settingsPage.autoExecute.actionHeader}
          </div>

          {autoExecute && (
            <div className="border-b border-zinc-800 py-3 last:border-0 sm:contents sm:border-0 sm:py-0">
              <div className="text-xs text-zinc-300">{t.settingsPage.autoExecute.label}</div>
              <div className={`mt-1 text-[11px] sm:mt-0 sm:text-center ${autoExecute.enabled ? "text-emerald-400" : "text-zinc-400"}`}>
                {autoExecute.enabled
                  ? t.settingsPage.autoExecute.enabled
                  : t.settingsPage.autoExecute.disabled}
              </div>
              <button type="button"
                      disabled={autoExecuteBusy || (!autoExecute.enabled && !canEnableAutoExecute)}
                      onClick={toggleAutoExecute}
                      className={`mt-2 sm:mt-0 sm:justify-self-center ${autoExecute.enabled ? "btn" : "btn-primary"}`}>
                {autoExecute.enabled
                  ? t.settingsPage.autoExecute.disableAction
                  : t.settingsPage.autoExecute.enableAction}
              </button>
              <div className="mt-1 text-[11px] text-zinc-500 sm:col-span-3">
                {!autoExecute.paper_mode
                  ? t.settingsPage.autoExecute.liveModeHint
                  : !autoExecute.ai_configured
                    ? t.settingsPage.autoExecute.aiKeyMissingHint
                    : t.settingsPage.autoExecute.paperModeHint}
              </div>
            </div>
          )}

          {autoExecuteDefaultRow && (
            <div className="border-b border-zinc-800 py-3 last:border-0 sm:contents sm:border-0 sm:py-0">
              {autoExecute && (
                <div className="hidden border-t border-zinc-800 sm:col-span-3 sm:mt-2 sm:block" />
              )}
              <div className="text-xs text-zinc-300">{t.settingsPage.autoExecute.defaultLabel}</div>
              <div className={`mt-1 text-[11px] sm:mt-0 sm:text-center ${autoExecuteDefaultOn ? "text-emerald-400" : "text-zinc-400"}`}>
                {autoExecuteDefaultOn
                  ? t.settingsPage.autoExecute.enabled
                  : t.settingsPage.autoExecute.disabled}
              </div>
              <button type="button"
                      disabled={busyKey === AUTO_EXECUTE_KEY || (!autoExecuteDefaultOn && !canEnableAutoExecute)}
                      onClick={toggleAutoExecuteDefault}
                      className={`mt-2 sm:mt-0 sm:justify-self-center ${autoExecuteDefaultOn ? "btn" : "btn-primary"}`}>
                {autoExecuteDefaultOn
                  ? t.settingsPage.autoExecute.disableAction
                  : t.settingsPage.autoExecute.enableAction}
              </button>
              <div className="mt-1 text-[11px] text-zinc-500 sm:col-span-3">
                {!autoExecuteDefaultOn && !canEnableAutoExecute
                  ? t.settingsPage.autoExecute.blockedHint
                  : t.settingsPage.autoExecute.defaultHint}
              </div>
            </div>
          )}
        </div>
      )}
      {rowFeedback[AUTO_EXECUTE_KEY]?.status === "error" && (
        <ErrorNote text={rowFeedback[AUTO_EXECUTE_KEY].message ?? ""} className="mt-1" />
      )}
      {rowFeedback[AUTO_EXECUTE_KEY]?.status === "success" && (
        <div role="status" className="mt-1 text-[11px] text-emerald-400">{rowFeedback[AUTO_EXECUTE_KEY].message}</div>
      )}
    </Section>
  );
}
