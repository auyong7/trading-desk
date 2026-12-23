import { FormEvent, useEffect, useState } from "react";
import { Section, ErrorNote } from "../ui";
import { api, errorText } from "../../api/client";
import { useT } from "../../i18n";
import { Feedback, IDLE_FEEDBACK } from "./common";

export default function ChangePasswordPanel() {
  const t = useT();
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [code, setCode] = useState("");
  const [needsCode, setNeedsCode] = useState(false);
  const [pwBusy, setPwBusy] = useState(false);
  const [pwFeedback, setPwFeedback] = useState<Feedback>(IDLE_FEEDBACK);

  useEffect(() => {
    (async () => {
      try {
        setNeedsCode((await api.get<{ enabled: boolean }>("/auth/2fa/status")).enabled);
      } catch {
        setNeedsCode(true); // unknown: offer the field, it isn't required
      }
    })();
  }, []);

  const onChangePassword = async (e: FormEvent) => {
    e.preventDefault();
    setPwFeedback(IDLE_FEEDBACK);
    if (newPassword !== confirmPassword) {
      setPwFeedback({ status: "error", message: t.settingsPage.changePassword.errorMismatch });
      return;
    }
    setPwBusy(true);
    try {
      await api.post("/auth/change-password", {
        current_password: currentPassword,
        new_password: newPassword,
        code: code || undefined,
      });
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setCode("");
      setPwFeedback({ status: "success", message: t.settingsPage.changePassword.success });
    } catch (err) {
      setPwFeedback({ status: "error", message: errorText(err) });
    } finally {
      setPwBusy(false);
    }
  };

  return (
  <Section title={t.settingsPage.changePassword.title}>
    <form onSubmit={onChangePassword} className="space-y-2">
      <div>
        <label className="label normal-case !text-xs" htmlFor="current-password">{t.settingsPage.changePassword.currentPasswordLabel}</label>
        <input id="current-password" type="password" required className="input w-full"
               value={currentPassword} onChange={(e) => setCurrentPassword(e.target.value)} />
      </div>
      <div>
        <label className="label normal-case !text-xs" htmlFor="new-password">{t.settingsPage.changePassword.newPasswordLabel}</label>
        <input id="new-password" type="password" required minLength={12} className="input w-full"
               value={newPassword} onChange={(e) => setNewPassword(e.target.value)} />
      </div>
      <div>
        <label className="label normal-case !text-xs" htmlFor="confirm-password">{t.settingsPage.changePassword.confirmPasswordLabel}</label>
        <input id="confirm-password" type="password" required className="input w-full"
               value={confirmPassword} onChange={(e) => setConfirmPassword(e.target.value)} />
      </div>
      {needsCode && (
        <div>
          <label className="label normal-case !text-xs" htmlFor="change-password-code">{t.settingsPage.changePassword.codeLabel}</label>
          <input id="change-password-code" type="text" className="input w-full"
                 value={code} onChange={(e) => setCode(e.target.value)} />
        </div>
      )}
      {pwFeedback.status === "error" && <ErrorNote text={pwFeedback.message ?? ""} />}
      {pwFeedback.status === "success" && <div role="status" className="text-xs text-emerald-400">{pwFeedback.message}</div>}
      <button type="submit" disabled={pwBusy} className="btn-primary">
        {pwBusy ? t.settingsPage.changePassword.submitting : t.settingsPage.changePassword.submit}
      </button>
    </form>
  </Section>
  );
}
