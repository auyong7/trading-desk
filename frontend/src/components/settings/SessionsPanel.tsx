import { useEffect, useRef, useState } from "react";
import { Section, ErrorNote } from "../ui";
import { api, errorText } from "../../api/client";
import { useT } from "../../i18n";
import { Feedback, IDLE_FEEDBACK } from "./common";

export default function SessionsPanel() {
  const t = useT();
  const [sessionsBusy, setSessionsBusy] = useState(false);
  const [sessionsFeedback, setSessionsFeedback] = useState<Feedback>(IDLE_FEEDBACK);
  const [logoutOthersArmed, setLogoutOthersArmed] = useState(false);
  const logoutOthersTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => () => {
    if (logoutOthersTimerRef.current) clearTimeout(logoutOthersTimerRef.current);
  }, []);

  const cancelLogoutOthersConfirm = () => {
    if (logoutOthersTimerRef.current) clearTimeout(logoutOthersTimerRef.current);
    setLogoutOthersArmed(false);
  };

  const onLogoutOthers = async () => {
    setSessionsBusy(true);
    setSessionsFeedback(IDLE_FEEDBACK);
    try {
      const result = await api.post<{ revoked: number }>("/auth/logout-others");
      setSessionsFeedback({
        status: "success",
        message: result.revoked === 1
          ? t.settingsPage.sessions.revokedCountOne
          : t.settingsPage.sessions.revokedCountMany(result.revoked),
      });
    } catch (err) {
      setSessionsFeedback({ status: "error", message: errorText(err) });
    } finally {
      setSessionsBusy(false);
    }
  };

  const onLogoutOthersButtonClick = () => {
    if (!logoutOthersArmed) {
      setLogoutOthersArmed(true);
      logoutOthersTimerRef.current = setTimeout(() => setLogoutOthersArmed(false), 5000);
      return;
    }
    cancelLogoutOthersConfirm();
    onLogoutOthers();
  };

  return (
  <Section title={t.settingsPage.sessions.title}>
    <div className="flex items-center gap-2">
      <button type="button" disabled={sessionsBusy} onClick={onLogoutOthersButtonClick}
              className={logoutOthersArmed ? "btn-danger" : "btn"}>
        {sessionsBusy
          ? t.settingsPage.sessions.loggingOut
          : logoutOthersArmed
            ? t.settingsPage.sessions.confirmButton
            : t.settingsPage.sessions.logoutOthersButton}
      </button>
      {logoutOthersArmed && !sessionsBusy && (
        <button type="button" className="btn" onClick={cancelLogoutOthersConfirm}>
          {t.settingsPage.sessions.cancelButton}
        </button>
      )}
    </div>
    {sessionsFeedback.status === "error" && <ErrorNote text={sessionsFeedback.message ?? ""} className="mt-2" />}
    {sessionsFeedback.status === "success" && (
      <div role="status" className="mt-2 text-xs text-emerald-400">{sessionsFeedback.message}</div>
    )}
  </Section>
  );
}
