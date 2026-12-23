import { FormEvent, useEffect, useState } from "react";
import { Section, ErrorNote } from "../ui";
import { api, errorText } from "../../api/client";
import { useT } from "../../i18n";
import { Feedback, IDLE_FEEDBACK } from "./common";

interface TotpStatus { enabled: boolean }
interface TotpSetupData { secret: string; otpauth_uri: string; qr_code_data_uri: string }

export default function TwoFactorPanel({ t }: { t: ReturnType<typeof useT> }) {
  const [status, setStatus] = useState<TotpStatus | null>(null);
  const [setupData, setSetupData] = useState<TotpSetupData | null>(null);
  const [enableCode, setEnableCode] = useState("");
  const [backupCodes, setBackupCodes] = useState<string[] | null>(null);
  const [setupPassword, setSetupPassword] = useState("");
  const [disablePassword, setDisablePassword] = useState("");
  const [disableCode, setDisableCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<Feedback>(IDLE_FEEDBACK);

  const load = async () => {
    try {
      setStatus(await api.get<TotpStatus>("/auth/2fa/status"));
    } catch (err) {
      setFeedback({ status: "error", message: errorText(err) });
    }
  };
  // eslint-disable-next-line react-hooks/set-state-in-effect -- intentional: fetches 2FA status once on mount, which requires a state update once the request resolves
  useEffect(() => { load(); }, []);

  const startSetup = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setFeedback(IDLE_FEEDBACK);
    try {
      setSetupData(await api.post<TotpSetupData>("/auth/2fa/setup", { password: setupPassword }));
      setSetupPassword("");
    } catch (err) {
      setFeedback({ status: "error", message: errorText(err) });
    } finally {
      setBusy(false);
    }
  };

  const confirmEnable = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setFeedback(IDLE_FEEDBACK);
    try {
      const result = await api.post<{ backup_codes: string[] }>("/auth/2fa/enable", { code: enableCode });
      setBackupCodes(result.backup_codes);
      setSetupData(null);
      setEnableCode("");
      await load();
    } catch (err) {
      setFeedback({ status: "error", message: errorText(err) });
    } finally {
      setBusy(false);
    }
  };

  const disable = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setFeedback(IDLE_FEEDBACK);
    try {
      await api.post("/auth/2fa/disable", { password: disablePassword, code: disableCode || undefined });
      setDisablePassword("");
      setDisableCode("");
      setFeedback({ status: "success", message: t.settingsPage.twoFactor.disabledMessage });
      await load();
    } catch (err) {
      setFeedback({ status: "error", message: errorText(err) });
    } finally {
      setBusy(false);
    }
  };

  const downloadBackupCodes = () => {
    if (!backupCodes) return;
    const blob = new Blob([backupCodes.join("\n") + "\n"], { type: "text/plain" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "backup-codes.txt";
    a.click();
    URL.revokeObjectURL(url);
  };

  if (!status) return null;

  return (
    <Section title={t.settingsPage.twoFactor.title}>
      {feedback.status === "error" && <ErrorNote text={feedback.message ?? ""} />}
      {feedback.status === "success" && <div role="status" className="text-xs text-emerald-400">{feedback.message}</div>}

      {backupCodes ? (
        <div className="space-y-2">
          <p className="text-xs font-semibold text-zinc-200">{t.settingsPage.twoFactor.backupCodesTitle}</p>
          <p className="text-[11px] text-zinc-500">{t.settingsPage.twoFactor.backupCodesHint}</p>
          <ul className="grid grid-cols-2 gap-1 rounded border border-zinc-800 p-2 font-mono text-xs text-emerald-400">
            {backupCodes.map((c) => <li key={c}>{c}</li>)}
          </ul>
          <div className="flex gap-2">
            <button type="button" className="btn-secondary" onClick={downloadBackupCodes}>
              {t.settingsPage.twoFactor.backupCodesDownload}
            </button>
            <button type="button" className="btn-primary" onClick={() => setBackupCodes(null)}>
              {t.settingsPage.twoFactor.backupCodesDone}
            </button>
          </div>
        </div>
      ) : setupData ? (
        <form onSubmit={confirmEnable} className="space-y-2">
          <img src={setupData.qr_code_data_uri} alt="" className="h-40 w-40 rounded border border-zinc-800" />
          <p className="text-[11px] text-zinc-500">{t.settingsPage.twoFactor.manualEntryLabel}</p>
          <p className="break-all font-mono text-xs text-emerald-400">{setupData.secret}</p>
          <div>
            <label className="label normal-case !text-xs" htmlFor="enable-code">
              {t.settingsPage.twoFactor.confirmCodeLabel}
            </label>
            <input id="enable-code" type="text" required autoFocus className="input w-full"
                   value={enableCode} onChange={(e) => setEnableCode(e.target.value)} />
          </div>
          <div className="flex gap-2">
            <button type="submit" disabled={busy} className="btn-primary">
              {busy ? t.settingsPage.twoFactor.confirming : t.settingsPage.twoFactor.confirmButton}
            </button>
            <button type="button" className="btn" onClick={() => setSetupData(null)}>
              {t.settingsPage.twoFactor.cancelButton}
            </button>
          </div>
        </form>
      ) : status.enabled ? (
        <div>
          <div className="mb-2 text-xs text-emerald-400">{t.settingsPage.twoFactor.statusEnabled}</div>
          <form onSubmit={disable} className="space-y-2">
            <p className="text-xs font-semibold text-zinc-200">{t.settingsPage.twoFactor.disableTitle}</p>
            <div>
              <label className="label normal-case !text-xs" htmlFor="disable-password">
                {t.settingsPage.twoFactor.disablePasswordLabel}
              </label>
              <input id="disable-password" type="password" required className="input w-full"
                     value={disablePassword} onChange={(e) => setDisablePassword(e.target.value)} />
            </div>
            <div>
              <label className="label normal-case !text-xs" htmlFor="disable-code">
                {t.settingsPage.twoFactor.disableCodeLabel}
              </label>
              <input id="disable-code" type="text" required className="input w-full"
                     value={disableCode} onChange={(e) => setDisableCode(e.target.value)} />
            </div>
            <button type="submit" disabled={busy} className="btn-danger">
              {busy ? t.settingsPage.twoFactor.disabling : t.settingsPage.twoFactor.disableButton}
            </button>
          </form>
        </div>
      ) : (
        <form onSubmit={startSetup} className="space-y-2">
          <div className="text-xs text-zinc-400">{t.settingsPage.twoFactor.statusDisabled}</div>
          <div>
            <label className="label normal-case !text-xs" htmlFor="setup-password">
              {t.settingsPage.twoFactor.setupPasswordLabel}
            </label>
            <input id="setup-password" type="password" required className="input w-full"
                   value={setupPassword} onChange={(e) => setSetupPassword(e.target.value)} />
          </div>
          <button type="submit" disabled={busy} className="btn-primary">
            {t.settingsPage.twoFactor.enableButton}
          </button>
        </form>
      )}
    </Section>
  );
}
